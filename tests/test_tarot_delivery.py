"""Reproduce the web regressions on frozen layouts with no network calls."""

from tests.example_text import CASES
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from tarot.config import Settings
from tarot.element_analysis import ElementAdjacencyError
from tarot.knowledge import Knowledge, reading_knowledge
from tarot.llm import DirectionMismatch, safe_output_failure, validate_report
from tarot.models import PrepareInput
from tarot.service import Service
from tarot.store import Store
from tests.test_element_analysis import ProjectSpread, generate_report, three_cards


class DeliveryRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pack = Knowledge()
        cls.facts = pack.draw("test", three_cards().model_dump(), ProjectSpread())
        cls.notes = pack.retrieve(cls.facts)

    def test_wings_are_neighbors_of_the_center_only(self):
        valid = (
            CASES["tarot_01"],
            CASES["tarot_02"],
            CASES["tarot_03"], CASES["tarot_04"],
            CASES["tarot_05"], CASES["tarot_06"],
            CASES["tarot_07"], CASES["tarot_08"],
            CASES["tarot_09"], CASES["tarot_10"],
        )
        invalid = (
            CASES["tarot_11"], CASES["tarot_12"], CASES["tarot_13"],
            CASES["tarot_14"], CASES["tarot_15"],
            CASES["tarot_16"], CASES["tarot_17"], CASES["tarot_18"],
            CASES["tarot_19"],
            CASES["tarot_20"],
        )
        for text in valid:
            with self.subTest(text=text):
                validate_report(generate_report(self.facts, text), self.facts, self.notes)
        for text in invalid:
            with self.subTest(text=text):
                with self.assertRaises(ElementAdjacencyError) as exc:
                    validate_report(generate_report(self.facts, text), self.facts, self.notes)
                detail = safe_output_failure(exc.exception)
                self.assertEqual(detail["adjacent_positions"], [[1, 2], [2, 3]])
                self.assertNotIn(text, str(detail))

    def test_orientation_only_in_model_input(self):
        old = deepcopy(self.notes)
        for card in reading_knowledge(self.notes)["cards"]:
            self.assertIn(card["orientation"], card["primary_meanings"])
            self.assertNotIn("reversed" if card["orientation"] == "upright" else "upright",
                             card["primary_meanings"])
        self.assertEqual(self.notes, old)

    def test_report_v1_v2_both_directions(self):
        for version in ("1.0", "2.0"):
            field = "text" if version == "1.0" else "meaning"
            for pos, text, valid in [
                (0, CASES["tarot_21"], True), (0, CASES["tarot_22"], True),
                (0, CASES["tarot_23"], True), (1, CASES["tarot_24"], True),
                (1, CASES["tarot_25"], True), (0, CASES["tarot_26"], False),
                (0, CASES["tarot_27"], False),
                (0, CASES["tarot_28"], False), (1, CASES["tarot_29"], False),
                (1, CASES["tarot_30"], False),
            ]:
                with self.subTest(version=version, text=text):
                    report = generate_report(self.facts, "条件尚需核实。", version)
                    report["per_card"][pos][field] = text
                    if valid:
                        validate_report(report, self.facts, self.notes, version=version)
                    else:
                        with self.assertRaises(DirectionMismatch) as exc:
                            validate_report(report, self.facts, self.notes, version=version)
                        self.assertEqual(safe_output_failure(exc.exception)["position"], pos + 1)


class DirectionRetry(unittest.IsolatedAsyncioTestCase):
    async def test_repair_bound_to_one_cast(self):
        draw = Knowledge.draw
        for recover in (True, False):
            with self.subTest(recover=recover), TemporaryDirectory() as tmp:
                root = Path(tmp)
                model = AsyncMock()
                calls = []

                def answer(context, repair):
                    notes = context["knowledge"]["cards"]
                    self.assertNotIn("upright", notes[0]["primary_meanings"])
                    self.assertNotIn("reversed", notes[1]["primary_meanings"])
                    report = generate_report(context["facts"], "可比较过去和未来。")
                    if not repair or not recover:
                        report["per_card"][0]["text"] = CASES["tarot_delivery_01"]
                    calls.append(repair)
                    return report, {}

                model.generate.side_effect = answer
                service = Service(Settings(data_home=root), Store(root / "test.sqlite3"),
                                  Knowledge(), model)
                op = service.prepare(PrepareInput(host=dict(profile_id="local", session_id="s",
                    source_event_id="first", call_id="c"), reading=three_cards()))
                try:
                    with patch.object(Knowledge, "draw", lambda p, cid, r: draw(p, cid, r, ProjectSpread())):
                        result = await service.execute(op["request_id"], "local", 120000)
                    self.assertEqual(len(calls), 2)
                    self.assertIn("第1位", calls[1])
                    self.assertNotIn("未抽取的对照", str(result) + calls[1])
                    self.assertEqual(result["metadata"]["calls"][0]["validation_failure"],
                                     dict(code="INVALID_CARD_DIRECTION", position=1, orientation="reversed"))
                    self.assertEqual(result["status"], "succeeded" if recover else "failed")
                    if not recover:
                        self.assertIsNone(result["report"])
                        self.assertEqual(result["error"]["code"], "INVALID_CARD_DIRECTION")
                        self.assertEqual(result["metadata"]["calculation_status"], "succeeded")
                    with service.store.connect() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM casts").fetchone()[0], 1)
                finally:
                    await service.close()
