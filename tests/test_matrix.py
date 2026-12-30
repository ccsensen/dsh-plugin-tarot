"""Seeded offline coverage of all card directions. Production draws remain random."""
import random
import unittest

from tarot.card_combinations import analyze_combinations
from tarot.contract import TEMPLATES
from tarot.element_analysis import analyze_elements
from tarot.knowledge import Knowledge, public_facts, reading_knowledge
from tarot.llm import validate_report
from tarot.local_report import LocalReport
from tarot.models import ReadingInput
from tarot.orientation_analysis import analyze_orientation
from tarot.trend import validate_trend


class LocalMatrix(unittest.IsolatedAsyncioTestCase):
    async def test_card_and_direction_coverage(self):
        knowledge = Knowledge()
        observed = set()
        for seed in range(240):
            template = TEMPLATES[seed % len(TEMPLATES)]
            with self.subTest(seed=seed, template=template):
                options = dict(option_a="读书", option_b="就业") if template=="decision_ab_5" else {}
                request = ReadingInput(question="如何推进项目？", template_id=template, **options).model_dump()
                facts = knowledge.draw("sample", request, rng=random.Random(seed))
                drawn = [(card["card_id"],card["orientation"]) for card in facts["cards"]]
                observed.update(drawn)
                notes = knowledge.retrieve(facts)
                links = analyze_combinations(facts, notes)
                elements = analyze_elements(facts, notes)
                directions = analyze_orientation(facts, links, elements)
                raw,_ = await LocalReport().generate(dict(facts=public_facts(facts),knowledge=reading_knowledge(notes),
                    card_combinations=links,element_analysis=elements,orientation_analysis=directions))
                report = validate_report(raw,facts,notes,version="1.0",element_analysis=elements)
                validate_trend(report,None)
                self.assertEqual([(c["card_id"],c["orientation"]) for c in report["per_card"]],drawn)
        self.assertEqual(len(observed),156)
