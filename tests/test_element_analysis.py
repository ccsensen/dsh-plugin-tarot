from tests.example_text import CASES
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from tarot.analysis_features import analyze
from tarot.element_analysis import analyze_elements
from tarot.config import Settings
from tarot.knowledge import Knowledge
from tarot.llm import validate_report
from tarot.models import FollowupInput, PrepareInput, ReadingInput, RetryInput
from tarot.service import Service
from tarot.store import Store


class ProjectSpread:
    """TR3-F06: reverse the first card, leave the Hermit and Three of Wands upright."""

    def shuffle(self, ids):
        top = ["eight_of_pentacles", "hermit", "three_of_wands"]
        ids[:] = top + [i for i in ids if i not in top]
        self.orientations = iter((1, 0, 0))

    def randrange(self, limit):
        return next(self.orientations)


def three_cards():
    return ReadingInput(question="我的项目趋势如何？", template_id="past_present_future",
                        orientation_policy="mixed_50_50")


BAD = CASES["element_01"]
GOOD = CASES["element_02"]


def generate_report(facts, text, version="1.0", followup=False):
    cards = facts["cards"]

    def claim(*indices):
        ids = [cards[i]["card_id"] for i in indices]
        return dict(text="核对实际条件。", card_ids=ids, source_refs=["waite:" + i for i in ids])

    rows = [{**claim(i), **{k: c[k] for k in ("card_id", "position", "orientation", "correspondence")}}
            for i, c in enumerate(cards)]
    pair = dict(claim(2, 0), text=text)
    if version == "1.0":
        return dict(summary="仅作参考。", per_card=rows, combinations=[claim(0, 2)],
                    tree_relations=[pair], conclusions=[claim(1)], actions=[claim(1)], limitations=["注意条件。"])
    for row in rows:
        row.update(meaning=row.pop("text"), position_effect="当下条件", application="确认目标", observation="记录变化")
    result = dict(report_version=version, direct_answer=claim(1), conditions=[claim(1)],
                  limitations=["注意条件。"], per_card=rows,
                  actions=[dict(claim(i), rationale="避免遗漏", completion_check="查看记录") for i in range(3)])
    if followup:
        return dict(result, kind="followup", relation_to_previous=pair)
    return dict(result, kind="initial", overview=claim(1), synthesis=[claim(0, 2)], blind_spots=[],
                kabbalah=dict(status="supported", explanation=CASES["element_analysis_01"], claims=[pair]), closing=claim(1))


class ElementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = Knowledge()

    def draw(self, left="wands", center="wands", right="wands", template="situation_obstacle_advice"):
        class Fixed:
            def shuffle(self, ids):
                top = [f"{rank}_of_{suit}" if suit else "magician"
                       for rank, suit in zip(("ace", "knight", "three"), (left, center, right))]
                ids[:] = top + [i for i in ids if i not in top]
        options = {"option_a": "转岗", "option_b": "留在原团队"} if template == "decision_ab_5" else {}
        reading = ReadingInput(**options, question="怎样改善工作沟通？", template_id=template, orientation_policy="upright_only")
        facts = self.pack.draw("example", reading.model_dump(), Fixed())
        return facts, self.pack.retrieve(facts)

    def test_examples_and_mixed(self):
        for left, right, state, support, pressure in [
            ("wands", "wands", "same_element", 2, 0),
            ("cups", "cups", "constrained", 0, 2),
            ("swords", "swords", "friendly", 2, 0),
            ("pentacles", "wands", "supported", 2, 0),
            ("swords", "cups", "mixed", 1, 1),
            (None, "cups", "partial", 0, 1),
        ]:
            with self.subTest(state=state):
                facts, notes = self.draw(left, "wands", right)
                original = deepcopy(facts)
                result = analyze_elements(facts, notes)
                row, = result["centers"]
                self.assertEqual(row["center"]["element"], "fire")
                self.assertEqual((row["assessment"], row["support_count"], row["constraint_count"]),
                                 (state, support, pressure))
                self.assertEqual(original, facts)
                facts["cards"].reverse()
                facts["cards"][1]["orientation"] = "reversed"
                self.assertEqual(analyze_elements(facts, notes), result)
                for version in ("gd-rws-features-1", "gd-rws-features-2"):
                    self.assertEqual(analyze(facts, notes, version)["element_centers"], [row])

    def test_unknown_and_unlisted(self):
        f, k = self.draw("cups", None, "cups")
        self.assertEqual(analyze_elements(f, k)["centers"][0]["assessment"], "unknown_center")
        f, k = self.draw("cups", "pentacles", "cups")
        self.assertEqual(analyze_elements(f, k)["centers"][0]["assessment"], "unknown")
        f, k = self.draw("pentacles", "swords", "pentacles", "past_present_future")
        self.assertEqual(analyze_elements(f, k)["centers"][0]["assessment"], "constrained")

    def test_no_implicit_adjacency(self):
        for template in ("relationship_7", "decision_ab_5", "sephiroth_10", "celtic_10"):
            f, k = self.draw(template=template)
            result = analyze(f, k)
            self.assertFalse(result["element_relation_scope"]["enabled"])
            self.assertEqual(result["element_centers"], [])
            self.assertEqual(result["adjacent_suit_relations"], [])
            elements = analyze_elements(f, k)
            self.assertEqual(elements["adjacent_positions"], [])
            self.assertIsNone(elements["center_position"])
            with self.assertRaisesRegex(ValueError, "邻"):
                validate_report(generate_report(f, CASES["element_analysis_02"]), f, k)
            validate_report(generate_report(f, CASES["element_analysis_03"]), f, k)
            for text in (CASES["element_analysis_04"],
                         CASES["element_03"],
                         CASES["element_analysis_05"]):
                validate_report(generate_report(f, text), f, k)
        f["reading"]["deck_profile"] = "thoth-v1"
        self.assertIsNone(analyze_elements(f, k))

    def test_tr3_f06_keeps_two_edges_even_without_center_suit(self):
        facts = self.pack.draw("test", three_cards().model_dump(), ProjectSpread())
        notes = self.pack.retrieve(facts)
        analysis = analyze_elements(facts, notes)
        self.assertEqual(analysis["adjacent_positions"], [[1, 2], [2, 3]])
        self.assertEqual(analysis["center_position"], 2)
        self.assertEqual(analysis["centers"][0]["assessment"], "unknown_center")
        for version in ("1.0", "2.0"):
            for follow in (False, True):
                with self.subTest(version=version, follow=follow):
                    with self.assertRaisesRegex(ValueError, "邻"):
                        validate_report(generate_report(facts, BAD, version, follow), facts, notes,
                                        version=version, followup=follow)
                    valid = generate_report(facts, GOOD, version, follow)
                    self.assertEqual(validate_report(valid, facts, notes, version=version, followup=follow), valid)

    def test_claims_bind_to_card_names_positions_or_references(self):
        facts = self.pack.draw("test", three_cards().model_dump(), ProjectSpread())
        notes = self.pack.retrieve(facts)
        for text in (CASES["element_04"], CASES["element_05"], CASES["element_06"],
                     CASES["element_07"], CASES["element_08"], CASES["element_09"],
                     CASES["element_10"], CASES["element_11"],
                     CASES["element_12"], CASES["element_13"],
                     CASES["element_14"], CASES["element_15"],
                     CASES["element_16"], CASES["element_17"]):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "邻"):
                validate_report(generate_report(facts, text), facts, notes)
        for text in (CASES["element_18"], CASES["element_19"],
                     CASES["element_20"], CASES["element_21"],
                     CASES["element_22"], CASES["element_23"],
                     CASES["element_24"], CASES["element_25"],
                     CASES["element_26"], CASES["element_27"], CASES["element_28"],
                     CASES["element_29"], CASES["element_30"],
                     CASES["element_31"], CASES["element_32"]):
            with self.subTest(text=text):
                validate_report(generate_report(facts, text), facts, notes)

    def test_summary_without_references_and_explicit_center(self):
        facts = self.pack.draw("test", three_cards().model_dump(), ProjectSpread())
        notes = self.pack.retrieve(facts)
        report = generate_report(facts, GOOD)
        for text in (CASES["element_33"], CASES["element_34"], CASES["element_35"],
                     CASES["element_36"], CASES["element_37"], CASES["element_38"], CASES["element_39"],
                     CASES["element_40"], CASES["element_41"], CASES["element_42"]):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "邻"):
                validate_report(dict(report, summary=text), facts, notes)
        for text in (CASES["element_43"], CASES["element_44"],
                     CASES["element_45"],
                     CASES["element_analysis_06"], CASES["element_analysis_07"], CASES["element_analysis_08"]):
            with self.subTest(text=text):
                validate_report(generate_report(facts, text), facts, notes)

    def test_summary_and_nested_fields_are_checked(self):
        facts, notes = self.draw()
        report = generate_report(facts, CASES["element_analysis_09"])
        validate_report(report, facts, notes)
        report["summary"] = CASES["element_analysis_10"]
        with self.assertRaisesRegex(ValueError, "邻"):
            validate_report(report, facts, notes)
        report = generate_report(facts, CASES["element_analysis_11"], "2.0")
        report["actions"][0]["rationale"] = "第一位和第三位为邻牌。"
        with self.assertRaisesRegex(ValueError, "邻"):
            validate_report(report, facts, notes, version="2.0")


class ElementServiceTests(unittest.IsolatedAsyncioTestCase):
    """Only the draw order and provider JSON are fixed. Service and SQLite are real."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.host = dict(profile_id="local", session_id="test", source_event_id="read", call_id="read")
        original = Knowledge.draw

        def draw(pack, cid, reading):
            return original(pack, cid, reading, ProjectSpread())

        self.enterContext(patch.object(Knowledge, "draw", draw))

    def service_for(self, version, *answers):
        cfg = Settings(data_home=self.root, report_version=version)
        provider = AsyncMock()
        texts = iter(answers)

        def generate(context, repair):
            return generate_report(context["facts"], next(texts), version, "followup" in context), {}

        provider.generate.side_effect = generate
        svc = Service(cfg, Store(self.root / (version + ".sqlite3")), Knowledge(), provider)
        self.addAsyncCleanup(svc.close)
        return svc, svc.prepare(PrepareInput(host=self.host, reading=three_cards()))

    async def test_repair_and_followup_use_same_edges_without_redrawing(self):
        for version in ("1.0", "2.0"):
            with self.subTest(version=version):
                service, prepared = self.service_for(version, BAD, GOOD, BAD, GOOD)
                initial = await service.execute(prepared["request_id"], "local", 120000)
                self.assertEqual(initial["status"], "succeeded", initial["error"])
                follow = service.followup(initial["cast_id"], FollowupInput(
                    host={**self.host, "source_event_id": "next"}, question="第1和3位真的相邻吗？"))
                answer = await service.execute(follow["request_id"], "local", 120000)
                self.assertEqual(answer["status"], "succeeded", answer["error"])
                self.assertEqual(answer["facts"], initial["facts"])
                self.assertEqual(service.model.generate.await_count, 4)
                for row in (initial, answer):
                    self.assertIn(GOOD, row["report_markdown"])
                    self.assertNotIn(BAD, json.dumps(row, ensure_ascii=False))
                    self.assertEqual(row["metadata"]["calls"][0]["validation_failure"]["code"],
                                     "INVALID_ELEMENT_ADJACENCY")
                for i, call in enumerate(service.model.generate.await_args_list):
                    context, repair = call.args
                    self.assertEqual(context["element_analysis"]["adjacent_positions"], [[1, 2], [2, 3]])
                    self.assertEqual(context["element_analysis"], initial["metadata"]["element_analysis"])
                    self.assertEqual(context["card_combinations"]["links"][2]["positions"], [1, 3])
                    if i % 2:
                        self.assertIn("邻", repair)
                        self.assertNotIn(BAD, repair)
                    else:
                        self.assertIsNone(repair)
                with service.store.connect() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM casts").fetchone()[0], 1)
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 2)

    async def test_double_failure_keeps_original_spread_for_explicit_retry(self):
        service, prepared = self.service_for("1.0", BAD, BAD, GOOD)
        bad = await service.execute(prepared["request_id"], "local", 120000)
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(bad["error"]["code"], "INVALID_ELEMENT_ADJACENCY")
        self.assertIsNone(bad["report"])
        self.assertIsNone(bad["report_markdown"])
        self.assertEqual(bad["metadata"]["calculation_status"], "succeeded")
        with service.store.connect() as db:
            row = db.execute("SELECT state,report,metadata FROM attempts").fetchone()
            self.assertEqual((row["state"], row["report"]), ("failed", None))
            self.assertNotIn(BAD, row["metadata"])
        retry = service.retry(bad["cast_id"], RetryInput(
            host={**self.host, "source_event_id": "again"}, attempt_id=bad["interpretation_id"]))
        ok = await service.execute(retry["request_id"], "local", 120000)
        self.assertEqual(ok["status"], "succeeded", ok["error"])
        self.assertEqual(ok["facts"], bad["facts"])
        self.assertEqual(service.model.generate.await_count, 3)
