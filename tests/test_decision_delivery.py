"""A/B five-card regression tests. Local provider doubles, real report validation and store."""
from copy import deepcopy
from tests.example_text import CASES
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from tarot.config import Settings
from tarot.element_analysis import ElementAdjacencyError, analyze_elements
from tarot.knowledge import Knowledge
from tarot.llm import DeepSeek, safe_output_failure, validate_report
from tarot.models import FollowupInput, PrepareInput, ReadingInput, RetryInput
from tarot.service import Service
from tarot.store import Store
from tests.test_element_analysis import generate_report


def decision():
    return ReadingInput(question="该留任还是换工作？", option_a="留任", option_b="换工作",
                        template_id="decision_ab_5", orientation_policy="mixed_50_50")


class DecisionReportTests(unittest.TestCase):
    def setUp(self):
        pack = Knowledge()
        self.facts = pack.draw("test", decision().model_dump())
        self.notes = pack.retrieve(self.facts)

    def test_v1_fact_failures_have_safe_exact_paths(self):
        for code, path, value in [
            ("CARD_ORDER_OR_COUNT_MISMATCH", ["per_card"], None),
            ("CARD_FACT_MISMATCH", ["per_card", 2, "card_id"], "PRIVATE"),
            ("CARD_FACT_MISMATCH", ["per_card", 2, "position"], 1),
            ("CARD_CORRESPONDENCE_MISMATCH", ["per_card", 3, "correspondence"], {"PRIVATE": 1}),
            ("PER_CARD_ID_MISSING", ["per_card", 1, "card_ids"], ["PRIVATE"]),
            ("PER_CARD_SOURCE_MISMATCH", ["per_card", 4, "source_refs"], ["PRIVATE"]),
            ("UNKNOWN_CARD_OR_SOURCE", ["tree_relations", 0, "source_refs", 0], "PRIVATE"),
            ("UNKNOWN_CARD_OR_SOURCE", ["actions", 0, "card_ids", 0], "PRIVATE"),
            ("DUPLICATE_REFERENCE", ["combinations", 0, "source_refs", 1], None),
        ]:
            with self.subTest(code=code, path=path):
                report = generate_report(self.facts, "两项选择要分别核实。")
                node = report
                for key in path[:-1]:
                    node = node[key]
                if len(path) == 1:
                    node["per_card"].pop()
                else:
                    node[path[-1]] = node[0] if value is None else value
                with self.assertRaises(ValueError) as caught:
                    validate_report(report, self.facts, self.notes)
                detail = safe_output_failure(caught.exception)
                self.assertEqual(detail, dict(code=code, path=path))
                self.assertNotIn("PRIVATE", str(caught.exception))

    def test_comparisons_are_not_layout_edges(self):
        for version in ("1.0", "2.0"):
            for followup in (False, True):
                def validate(text):
                    report = generate_report(self.facts, text, version, followup)
                    return validate_report(report, self.facts, self.notes, version=version, followup=followup)
                for text in (CASES["decision_delivery_01"], CASES["decision_delivery_02"], CASES["decision_delivery_03"],
                             CASES["decision_delivery_04"],
                             CASES["decision_delivery_05"]):
                    with self.subTest(text=text, version=version, followup=followup):
                        with self.assertRaises(ElementAdjacencyError) as err:
                            validate(text)
                        self.assertEqual(err.exception.details["adjacent_positions"], [])
                        self.assertNotIn(text, str(err.exception.details))
                for text in (CASES["decision_delivery_06"], CASES["decision_delivery_07"],
                             CASES["decision_delivery_08"], CASES["decision_delivery_09"], CASES["decision_delivery_10"],
                             CASES["decision_delivery_11"]):
                    validate(text)


class DecisionServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = Settings(data_home=Path(tmp.name), api_key="fake", structured_json_gateway=True)
        model = DeepSeek(cfg)
        self.create = AsyncMock()
        model.client.chat.completions.create = self.create
        self.service = Service(cfg, Store(cfg.data_home / "test.sqlite3"), Knowledge(), model)
        self.addAsyncCleanup(self.service.close)
        self.host = dict(profile_id="test", session_id="test", source_event_id="start", call_id="start")
        self.initial = self.service.prepare(PrepareInput(host=self.host, reading=decision()))
        self.requests = []

    def provider(self, *mistakes):
        steps = iter(mistakes)

        def answer(**kw):
            messages = kw["messages"]
            data = json.loads(messages[1]["content"])["input"]
            self.requests.append((messages, data))
            report = generate_report(data["facts"], "比较两个选择的条件。")
            mistake = next(steps)
            if mistake in ("ref", "wrong_ref", "extra", "missing", "wrong_card"):
                for row in report["per_card"]:
                    row["correspondence"] = {"ref": row["card_id"]}
                last = report["per_card"][-1]
                if mistake == "wrong_ref":
                    last["correspondence"]["ref"] = report["per_card"][0]["card_id"]
                if mistake == "extra":
                    last["correspondence"]["PRIVATE"] = True
                if mistake == "missing":
                    del last["correspondence"]
                if mistake == "wrong_card":
                    last["orientation"] = "upright" if last["orientation"] == "reversed" else "reversed"
            if mistake == "fact":
                report["per_card"][3]["correspondence"] = {"PRIVATE": "rejected"}
            if mistake == "edge":
                report["tree_relations"][0]["text"] = CASES["decision_delivery_12"]
            msg = SimpleNamespace(content=json.dumps(report, ensure_ascii=False))
            return SimpleNamespace(choices=[SimpleNamespace(finish_reason="stop", message=msg)],
                                   usage=None, id="test", model="fake")
        self.create.side_effect = answer

    async def execute(self, op):
        return await self.service.execute(op["request_id"], "test", 120000)

    async def test_provider_ref_is_bound_to_exact_card_and_frozen_facts(self):
        self.provider("ref")
        result = await self.execute(self.initial)
        self.assertEqual(result["status"], "succeeded")
        for row, card in zip(result["report"]["per_card"], result["facts"]["cards"], strict=True):
            self.assertEqual(row["correspondence"], card["correspondence"])
        prompt, sent = self.requests[0]
        self.assertIn("tree_relations 只写一项", prompt[0]["content"])
        for row in sent["per_card_template"]:
            self.assertEqual(row["correspondence"], {"ref": row["card_id"]})

    async def test_wrong_or_missing_reference_never_fills_missing_facts(self):
        facts = Knowledge().draw("test", decision().model_dump())
        notes = Knowledge().retrieve(facts)
        for mistake in ("wrong_ref", "extra", "missing", "wrong_card"):
            with self.subTest(mistake=mistake):
                self.provider(mistake)
                raw, _ = await self.service.model.generate({"facts": facts, "knowledge": notes})
                with self.assertRaises(ValueError):
                    validate_report(raw, facts, notes)

    async def test_targeted_repair_initial_and_followup(self):
        self.provider("fact", None, "edge", None)
        first = await self.execute(self.initial)
        self.assertEqual(first["status"], "succeeded")
        follow = self.service.followup(first["cast_id"], FollowupInput(
            host={**self.host, "source_event_id": "question"}, question="第四和第五位相邻吗？"))
        second = await self.execute(follow)
        self.assertEqual(second["status"], "succeeded")
        self.assertEqual(first["facts"], second["facts"])
        self.assertEqual(len(self.requests), 4)
        for messages, ctx in self.requests:
            self.assertNotIn("PRIVATE", str(messages))
            self.assertIn(CASES["spread_missing_layout"], messages[0]["content"])
            self.assertNotIn("三张横排", messages[0]["content"])
            self.assertNotIn("opposed", ctx["knowledge"]["element_rules"])
            self.assertNotIn("friendly", ctx["knowledge"]["element_rules"])
            self.assertEqual(len(ctx["per_card_template"]), 5)
            self.assertTrue(ctx["card_combinations"]["links"])
        for result, index, path in [(first, 1, ["per_card", 3, "correspondence"]),
                                    (second, 3, ["tree_relations", 0, "text"])]:
            failure = result["metadata"]["calls"][0]["validation_failure"]
            self.assertEqual(failure["path"], path)
            self.assertIn(json.dumps(path), self.requests[index][0][-1]["content"])
            self.assertNotIn("PRIVATE", str(result))
        self.assertIn("语义对照", self.requests[-1][0][-1]["content"])
        self.assertEqual(len(self.requests[-1][1]["previous_reports"]), 1)

    async def test_followup_omits_legacy_false_edge_without_mutating_history(self):
        self.provider("ref", "ref")
        first = await self.execute(self.initial)
        old = deepcopy(first["report"])
        old["tree_relations"][0]["text"] = CASES["decision_delivery_13"]
        with self.service.store.connect() as db:
            db.execute("UPDATE attempts SET report=? WHERE id=?",
                       (json.dumps(old), first["interpretation_id"]))
            db.commit()
        follow = self.service.followup(first["cast_id"], FollowupInput(
            host={**self.host, "source_event_id": "later"}, question="请比较第四和第五位。"))
        second = await self.execute(follow)
        self.assertEqual(second["status"], "succeeded")
        self.assertEqual(self.requests[1][1]["previous_reports"], [])
        self.assertEqual(second["facts"], first["facts"])
        history = self.service.store.cast(first["cast_id"], "test")
        self.assertEqual(history["attempts"][0]["report"], old)

    async def test_block_then_retry_without_drawing(self):
        self.provider("edge", "edge", None)
        failed = await self.execute(self.initial)
        self.assertIsNone(failed["report"])
        self.assertEqual(failed["error"]["code"], "INVALID_ELEMENT_ADJACENCY")
        retry = self.service.retry(failed["cast_id"], RetryInput(
            host={**self.host, "source_event_id": "retry"}, attempt_id=failed["interpretation_id"]))
        result = await self.execute(retry)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["facts"], failed["facts"])
        with self.service.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM casts").fetchone()[0], 1)
            self.assertFalse(any("PRIVATE" in row[0] for row in db.execute("SELECT metadata FROM attempts")))

    async def test_verified_three_card_prompt_preserves_element_rules(self):
        pack = Knowledge()
        facts = pack.draw("test", ReadingInput(question="项目进度如何？",
                          template_id="past_present_future").model_dump())
        notes = pack.retrieve(facts)
        context = dict(facts=facts, knowledge=notes, element_analysis=analyze_elements(facts, notes))
        original = deepcopy(context)
        self.provider(None)
        await self.service.model.generate(context)
        prompt, sent = self.requests[0]
        self.assertIn("三张横排", prompt[0]["content"])
        self.assertIn("friendly", sent["knowledge"]["element_rules"])
        self.assertEqual(context, original)
