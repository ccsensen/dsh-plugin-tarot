"""Real service, draw and temporary SQLite. Only the model response is controlled."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

from tarot.config import Settings
from tarot.knowledge import Knowledge
from tarot.models import FollowupInput, PrepareInput, ReadingInput, ReadingResponse, RetryInput
from tarot.service import Service
from tarot.store import Store
from tarot.trend import TrendViolation, validate_trend


WINDOW = dict(start_date="2027-01-01", end_date="2027-01-07", days=7, months=None,
              timezone="Asia/Shanghai", source="user_specified")
QUESTION = "请只分析2027年1月1日至1月7日我的项目趋势，不预测某一天能否签约。"
VALID = "2027年1月1日至7日仅观察项目趋势，不能确定1月3日能否签约。"


def response(context, summary):
    cards = context["facts"]["cards"]
    per_card = []
    for card in cards:
        claim = dict(text="可先梳理项目中的现实条件。", card_ids=[card["card_id"]],
                     source_refs=["waite:" + card["card_id"]])
        per_card.append({**claim, **{k: card[k] for k in ("position", "card_id", "orientation", "correspondence")}})
    return dict(summary=summary, per_card=per_card, combinations=[claim], tree_relations=[claim],
                conclusions=[claim], actions=[claim], limitations=["仅供参考。"]), {}


class TrendTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = Store(root / "test.sqlite3")
        self.model = AsyncMock()
        self.service = Service(Settings(data_home=root, report_version="1.0"),
                               self.store, Knowledge(), self.model)
        self.addAsyncCleanup(self.service.close)
        self.host = dict(profile_id="local", session_id="test", source_event_id="one", call_id="one")
        reading = ReadingInput(question=QUESTION, template_id="past_present_future", time_range=WINDOW)
        self.prepared = self.service.prepare(PrepareInput(host=self.host, reading=reading))

    async def execute(self, prepared, *summaries):
        values = iter(summaries)
        self.model.generate.side_effect = lambda context, repair: response(context, next(values))
        result = await self.service.execute(prepared["request_id"], "local", 120000)
        ReadingResponse.model_validate(result)
        return result

    async def test_same_attempt_repairs_only_body(self):
        result = await self.execute(self.prepared, "预示2027-01-04签约", VALID)
        self.assertEqual(result["status"], "succeeded", result["error"])
        self.assertEqual(result["report"]["summary"], VALID)
        self.assertIn("问题：" + QUESTION, result["report_markdown"])
        self.assertEqual(result["metadata"]["calls"][0]["validation_failure"]["code"], "INVALID_TREND")
        first, second = self.model.generate.await_args_list
        self.assertEqual(first.args[0]["facts"], second.args[0]["facts"])
        self.assertEqual(first.args[0]["facts"]["reading"]["time_range"], WINDOW)
        self.assertIsNone(first.args[1])
        self.assertIn("沿用原牌阵", second.args[1])
        self.assertNotIn("2027-01-04", second.args[1])
        self.assertEqual(len(self.store.cast(result["cast_id"], "local")["attempts"]), 1)
        self.assertEqual(await self.execute(self.prepared), result)
        self.assertEqual(self.model.generate.await_count, 2)

    async def test_double_violation_preserves_failure_and_allows_retry_without_redraw(self):
        bad = "原问题：预计2027-01-04签约"
        result = await self.execute(self.prepared, "未来半年可顺利推进", bad)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["code"], "INVALID_TREND")
        self.assertIsNone(result["report"])
        self.assertIsNone(result["report_markdown"])
        self.assertEqual(result["metadata"]["calculation_status"], "succeeded")
        self.assertEqual(self.model.generate.await_count, 2)
        with self.store.connect() as db:
            row = db.execute("SELECT state,report,metadata FROM attempts").fetchone()
            self.assertEqual((row["state"], row["report"]), ("failed", None))
            self.assertNotIn(bad, row["metadata"])
        self.assertNotIn(bad, json.dumps(result, ensure_ascii=False))
        retry = self.service.retry(result["cast_id"], RetryInput(
            host={**self.host, "source_event_id": "retry"}, attempt_id=result["interpretation_id"]))
        success = await self.execute(retry, VALID)
        self.assertEqual(success["status"], "succeeded")
        self.assertEqual(success["facts"], result["facts"])
        self.assertEqual(await self.execute(self.prepared), result)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM casts").fetchone()[0], 1)

    async def test_followup_uses_frozen_window(self):
        first = await self.execute(self.prepared, VALID)
        prepared = self.service.followup(first["cast_id"], FollowupInput(
            host={**self.host, "source_event_id": "follow"}, question="还要怎么准备？"))
        second = await self.execute(prepared, "观察期为2027年1月1日至8日。", VALID)
        self.assertEqual(second["status"], "succeeded", second["error"])
        self.assertEqual(second["facts"], first["facts"])
        self.assertEqual(self.model.generate.await_count, 3)
        self.assertEqual(second["metadata"]["calls"][0]["validation_failure"]["code"], "INVALID_TREND")

    def test_trend_guard(self):
        for text in ("预计2027-01-02签约", "不预测具体日期，但预计1月4日签约。", "结果牌预示3月1日收到回复",
                     "原问题：预计1月3日签约", "未来半年会很顺利", "2027-01-01至2027-01-08为观察期"):
            with self.subTest(text=text), self.assertRaises(TrendViolation):
                validate_trend({"per_card": [{"text": text}]}, WINDOW)
        validate_trend({"summary": VALID}, WINDOW)
        validate_trend({"summary": "过去2026-12-01至2026-12-30为背景，不预测1月3日能否签约。"}, WINDOW)
        with self.assertRaises(TrendViolation):
            validate_trend({"summary": "预计2027-01-02签约"}, None)
