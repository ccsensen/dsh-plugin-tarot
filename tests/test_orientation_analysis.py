import copy
import unittest

from tarot.card_combinations import analyze_combinations
from tarot.element_analysis import analyze_elements
from tarot.knowledge import Knowledge
from tarot.orientation_analysis import analyze_orientation, TYPES


class OrientationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pack = Knowledge()

    def analyze(self, ids, template="situation_obstacle_advice", scene="career", reversed_at=(1, 2, 3)):
        class Fixed:
            def shuffle(self, deck):
                deck[:] = ids + [c for c in deck if c not in ids]

        reading = dict(template_id=template, scene=scene, orientation_policy="upright_only")
        facts = self.pack.draw("test", reading, Fixed())
        if reversed_at:
            reading["orientation_policy"] = "mixed_50_50"
            for c in facts["cards"]:
                if c["position"] in reversed_at:
                    c["orientation"] = "reversed"
        original = copy.deepcopy(facts)
        notes = self.pack.retrieve(facts)
        combos = analyze_combinations(facts, notes)
        result = analyze_orientation(facts, combos, analyze_elements(facts, notes))
        self.assertEqual(facts, original)
        return result["cards"]

    def test_hermit_by_position(self):
        for pos, meaning, kind in [(1, "封闭", "internalized"), (2, "过度独立", "excessive"),
                                   (3, "寻求帮助", "insufficient"), (4, "沟通减少", "blocked")]:
            ids = ["strength", "magician"]
            ids.insert(min(pos, 3)-1, "hermit")
            template = "past_present_future" if pos == 4 else "situation_obstacle_advice"
            row = self.analyze(ids, template)[min(pos, 3)-1]
            self.assertEqual(row["reversal_type"], kind)
            self.assertIn(meaning, row["direction"])

    def test_specific_signals_and_release(self):
        rows = self.analyze(["sun", "temperance", "eight_of_swords"])
        self.assertEqual([r["reversal_type"] for r in rows], ["delayed", "excessive", None])
        self.assertIn("解脱", rows[2]["direction"])

    def test_scene_and_peer_disambiguation(self):
        ids = ["strength", "sun", "eight_of_swords"]
        self.assertEqual(self.analyze(ids)[0]["reversal_type"], "insufficient")
        self.assertEqual(self.analyze(ids, scene="reflection")[0]["reversal_type"], "internalized")
        ids[1] = "hermit"
        row = self.analyze(ids)[0]
        self.assertEqual(row["reversal_type"], "internalized")
        self.assertIn(2, row["related_positions"])

    def test_all_layouts_upright(self):
        for name, spread in self.pack.pack["spreads"].items():
            rows = self.analyze(["hermit"], name, reversed_at=())
            self.assertEqual(len(rows), spread["card_count"])
            self.assertTrue(all(not r["candidates"] and r["reversal_type"] is None for r in rows))
        self.assertIsNone(analyze_orientation({"reading":{"template_id":"thoth_fifteen_15",
                                                         "deck_profile":"thoth-v1"}}, None, None))

    def test_all_reversed_cards(self):
        seen = set()
        for card in self.pack.cards:
            ids = [card] + [c for c in self.pack.cards if c != card][:2]
            row = self.analyze(ids)[0]
            self.assertEqual(row["card_id"], card)
            seen.update(row["candidates"])
        self.assertEqual(seen, set(TYPES))
