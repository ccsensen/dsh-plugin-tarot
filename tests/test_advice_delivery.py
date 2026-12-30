"""TR6-18 and TR6-20. Fixed test draws only, no gateway or business data."""

from tests.example_text import CASES
import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from tarot.card_combinations import analyze_combinations
from tarot.config import Settings
from tarot.element_analysis import ElementAdjacencyError, analyze_elements
from tarot.knowledge import Knowledge
from tarot.llm import DirectionMismatch, ReportFactError, _advice_instructions, safe_output_failure, validate_report
from tarot.models import PrepareInput, ReadingInput
from tarot.service import Service
from tarot.store import Store
from tests.test_element_analysis import generate_report


class AdviceDraw:
    def __init__(self, case, orientations=(1, 0, 0)):
        self.ids = {
            18: ["five_of_swords", "seven_of_cups", "queen_of_cups"],
            20: ["three_of_cups", "five_of_wands", "king_of_pentacles"],
        }[case]
        self.orientations = iter(orientations)

    def shuffle(self, ids):
        ids[:] = self.ids + [cid for cid in ids if cid not in self.ids]

    def randrange(self, limit):
        return next(self.orientations)


def reading(case):
    return ReadingInput(template_id="situation_obstacle_advice",
                        question="我最近工作怎么样？" if case == 18 else "我想探索自我，了解自己的内在模式",
                        scene="career" if case == 18 else "reflection")


def fixture(case, orientations=(1, 0, 0)):
    pack = Knowledge()
    facts = pack.draw("fixed", reading(case).model_dump(), AdviceDraw(case, orientations))
    return facts, pack.retrieve(facts)


class AdviceTests(unittest.TestCase):
    def test_prompt_uses_actual_orientations_and_separates_edges_from_pairs(self):
        for directions in [(1, 0, 0), (0, 0, 0), (1, 1, 1)]:
            facts, notes = fixture(18, directions)
            ctx = dict(facts=facts, card_combinations=analyze_combinations(facts, notes),
                       element_analysis=analyze_elements(facts, notes))
            original = deepcopy(ctx)
            prompt = _advice_instructions(ctx)
            self.assertEqual(ctx, original)
            for card, reversed_ in zip(facts["cards"], directions):
                self.assertIn(card["name"] + ("逆位" if reversed_ else "正位"), prompt)
            self.assertEqual(prompt.count(CASES["advice_delivery_01"]), 2)
            self.assertIn("不引入五行", prompt)
            self.assertIn(CASES["advice_06"], prompt)
            self.assertEqual(_advice_instructions(dict(ctx, followup="如何落实？")), "")
            self.assertEqual(_advice_instructions(dict(ctx, element_analysis={"adjacent_positions": []})), "")
            for template in ("past_present_future", "decision_ab_5"):
                ctx["facts"]["reading"]["template_id"] = template
                self.assertEqual(_advice_instructions(ctx), "")

    def test_reversed_source_and_explicit_denial(self):
        facts, notes = fixture(18)
        report = generate_report(facts, CASES["advice_delivery_02"])
        report["per_card"][0]["text"] = CASES["advice_01"]
        report["per_card"][1]["text"] = CASES["advice_02"]
        validate_report(report, facts, notes)
        report["per_card"][0]["text"] = CASES["advice_03"]
        with self.assertRaises(DirectionMismatch) as caught:
            validate_report(report, facts, notes)
        self.assertEqual(safe_output_failure(caught.exception), {
            "code": "INVALID_CARD_DIRECTION", "orientation": "reversed", "observed": "upright",
            "position": 1, "path": ["per_card", 0, "text"], "attribution": "per_card",
        })

    def test_denial_does_not_hide_a_later_mismatch_or_change_card_ownership(self):
        facts, notes = fixture(20)
        report = generate_report(facts, CASES["advice_delivery_03"])
        report["per_card"][0]["text"] = CASES["advice_04"]
        validate_report(report, facts, notes)
        report["per_card"][0]["text"] = CASES["advice_05"]
        with self.assertRaises(DirectionMismatch) as caught:
            validate_report(report, facts, notes)
        detail = safe_output_failure(caught.exception)
        self.assertEqual((detail["path"], detail["position"], detail["attribution"], detail["observed"]),
                         (["per_card", 0, "text"], 2, "named_card", "reversed"))

    def test_identity_precedes_semantics_and_real_edges_stay_valid(self):
        facts, notes = fixture(20)
        report = generate_report(facts, CASES["advice_delivery_04"])
        validate_report(report, facts, notes)
        report["combinations"][0]["text"] = CASES["advice_delivery_05"]
        with self.assertRaises(ElementAdjacencyError):
            validate_report(report, facts, notes)
        report["per_card"][1].update(orientation="reversed", text=CASES["advice_delivery_06"])
        with self.assertRaises(ReportFactError):
            validate_report(report, facts, notes)


class AdviceRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_repair_rechecks_entire_report_on_original_cast(self):
        draw = Knowledge.draw
        for second_error in (None, "INVALID_CARD_DIRECTION", "INVALID_ELEMENT_ADJACENCY"):
            with self.subTest(second_error=second_error), TemporaryDirectory() as tmp:
                model = AsyncMock()

                def answer(ctx, repair):
                    report = generate_report(ctx["facts"], CASES["advice_delivery_07"])
                    if not repair or second_error == "INVALID_CARD_DIRECTION":
                        report["per_card"][1]["text"] = CASES["advice_delivery_08"]
                    if not repair or second_error == "INVALID_ELEMENT_ADJACENCY":
                        report["combinations"][0]["text"] = CASES["advice_delivery_09"]
                    return report, {}

                model.generate.side_effect = answer
                root = Path(tmp)
                service = Service(Settings(data_home=root), Store(root / "test.db"),
                                  Knowledge(), model)
                try:
                    op = service.prepare(PrepareInput(host=dict(profile_id="local", session_id="s",
                        source_event_id="e", call_id="c"), reading=reading(20)))
                    with patch.object(Knowledge, "draw", lambda pack, cid, r: draw(pack, cid, r, AdviceDraw(20))):
                        result = await service.execute(op["request_id"], "local", 120000)
                    self.assertEqual(model.generate.await_count, 2)
                    repair = model.generate.await_args.args[1]
                    self.assertIn('["per_card", 1, "text"]', repair)
                    self.assertIn('["combinations", 0, "text"]', repair)
                    self.assertIn("第2位", repair)
                    self.assertIn("[[1, 2], [2, 3]]", repair)
                    meta = result["metadata"]
                    failure = meta["calls"][0]["validation_failure"]
                    self.assertEqual(failure["related"][0]["positions"], [1, 3])
                    self.assertEqual(meta["calculation_status"], "succeeded")
                    self.assertEqual(len(meta["card_combinations"]["links"]), 3)
                    saved = service.get_cast(result["cast_id"], "local")
                    self.assertNotIn("PRIVATE", json.dumps(saved) + repair)
                    self.assertEqual(result["report"], saved["report"])
                    self.assertEqual(len(saved["attempts"]), 1)
                    if second_error:
                        self.assertEqual(result["error"]["code"], second_error)
                        self.assertIsNone(result["report"])
                    else:
                        self.assertEqual(result["status"], "succeeded")
                finally:
                    await service.close()
