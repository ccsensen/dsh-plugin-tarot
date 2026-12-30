import copy
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tarot.card_combinations import analyze_combinations
from tarot.config import Settings
from tarot.errors import DomainError
from tarot.element_analysis import analyze_elements
from tarot.knowledge import Knowledge
from tarot.orientation_analysis import analyze_orientation
from tarot.models import PrepareInput, FollowupInput, ReadingInput, ReadingResponse
from tarot.service import Service
from tarot.store import Store


class Example:
    def shuffle(self, ids):
        top = ["magician", "eight_of_swords", "strength"]
        ids[:] = top + [i for i in ids if i not in top]


class CombinationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.pack = Knowledge()
        self.reading = ReadingInput(question="我怎样改善工作中的沟通？",
                                    template_id="situation_obstacle_advice",
                                    orientation_policy="upright_only")

    def test_example(self):
        facts = self.pack.draw("example", self.reading.model_dump(), Example())
        before = copy.deepcopy(facts)
        result = analyze_combinations(facts, self.pack.retrieve(facts))
        self.assertEqual(facts, before)
        self.assertEqual([x["positions"] for x in result["links"]], [[1, 2], [2, 3], [1, 3]])
        self.assertEqual([x["relation"] for x in result["links"]], ["制约", "缓解", "支持"])
        self.assertEqual(result["links"][1]["card_ids"], ["eight_of_swords", "strength"])
        self.assertIn("束缚", result["links"][1]["interaction"])
        facts["cards"][1]["orientation"] = "reversed"
        rev = analyze_combinations(facts, self.pack.retrieve(facts))
        self.assertEqual(rev["links"][1]["reversed_positions"], [2])
        self.assertIn("解脱", rev["links"][1]["interaction"])
        self.assertEqual(rev["links"][2], result["links"][2])

    def test_templates(self):
        for template, spread in self.pack.pack["spreads"].items():
            with self.subTest(template=template):
                reading = dict(self.reading.model_dump(), template_id=template)
                facts = self.pack.draw("example", reading, random.Random(7))
                notes = self.pack.retrieve(facts)
                result = analyze_combinations(facts, notes)
                links = result["links"]
                self.assertEqual({i for link in links for i in link["positions"]},
                                 set(range(1, spread["card_count"] + 1)))
                self.assertEqual(len({tuple(sorted(link["positions"])) for link in links}), len(links))
                facts["cards"].reverse()
                self.assertEqual(result, analyze_combinations(facts, notes))
                facts["cards"].pop()
                with self.assertRaises(DomainError):
                    analyze_combinations(facts, notes)
        self.assertIsNone(analyze_combinations({"reading": {"deck_profile": "thoth-v1",
                                                              "template_id": "thoth_fifteen_15"}}, {}))

    async def test_model_inputs(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from tarot.analysis_features import analyze
        from tarot.llm import DeepSeek
        from tarot.report_policy import policy

        for version in ("1.0", "2.0"):
            selected = policy(version)
            pack = self.pack.with_quality_method() if selected.get("features_version") == "gd-rws-features-2" else self.pack
            facts = pack.draw("example", self.reading.model_dump(), Example())
            facts.pop("audit_shuffle")
            knowledge = pack.retrieve(facts)
            combos = analyze_combinations(facts, knowledge)
            context = dict(facts=facts, knowledge=knowledge, generation_policy=selected, card_combinations=combos)
            if version == "2.0":
                context["analysis_features"] = analyze(facts, knowledge, selected["features_version"])
            context["element_analysis"] = analyze_elements(facts, knowledge)
            context["orientation_analysis"] = analyze_orientation(facts, combos, context["element_analysis"])
            model = DeepSeek(Settings(api_key="test"))
            choice = SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content="{}"))
            mock = AsyncMock(return_value=SimpleNamespace(choices=[choice], model="test", usage=None, id="test"))
            model.client.chat.completions.create = mock
            try:
                await model.generate(context)
                messages = mock.await_args.kwargs["messages"]
                self.assertIn("orientation_analysis.cards", messages[0]["content"])
                self.assertEqual(json.loads(messages[1]["content"])["input"]["orientation_analysis"],
                                 context["orientation_analysis"])
                self.assertIn("element_analysis.centers", messages[0]["content"])
                self.assertIn("card_combinations.links", messages[0]["content"])
                self.assertEqual(json.loads(messages[1]["content"])["input"]["card_combinations"], combos)
            finally:
                await model.close()

    async def test_read_and_followup(self):
        contexts = []

        class Model:
            async def generate(self, context, repair):
                contexts.append(context)
                cards = context["facts"]["cards"]
                def claim(ids):
                    return dict(text="测试", card_ids=ids, source_refs=["waite:" + i for i in ids])
                rows = [{**claim([c["card_id"]]), **{k: c[k] for k in
                         ("card_id", "position", "orientation", "correspondence")}} for c in cards]
                pairs = [claim(link["card_ids"]) for link in context["card_combinations"]["links"]]
                return dict(summary="测试", per_card=rows, combinations=pairs, tree_relations=pairs,
                            conclusions=pairs, actions=pairs, limitations=["测试"]), {}

            async def close(self):
                pass

        with TemporaryDirectory() as directory:
            settings = Settings(data_home=Path(directory), report_version="1.0")
            service = Service(settings, Store(Path(directory) / "test.sqlite3"), self.pack, Model())
            try:
                host = dict(profile_id="local", session_id="test", source_event_id="a", call_id="a")
                op = service.prepare(PrepareInput(host=host, reading=self.reading))
                first = await service.execute(op["request_id"], "local", 120000)
                self.assertEqual(first["status"], "succeeded", first["error"])
                host.update(call_id="b", source_event_id="b")
                op = service.followup(first["cast_id"], FollowupInput(host=host, question="如何落实建议？"))
                follow = await service.execute(op["request_id"], "local", 120000)
                self.assertEqual(follow["status"], "succeeded", follow["error"])
                self.assertEqual(len(contexts), 2)
                elements = contexts[0]["element_analysis"]
                self.assertEqual(len(elements["centers"]), 1)
                self.assertEqual(contexts[1]["element_analysis"], elements)
                self.assertEqual(first["metadata"]["element_analysis"], elements)
                self.assertEqual(follow["metadata"]["element_analysis"], elements)
                self.assertEqual(contexts[0]["orientation_analysis"], contexts[1]["orientation_analysis"])
                for response in (first, follow):
                    self.assertEqual(response["metadata"]["orientation_analysis"], contexts[0]["orientation_analysis"])
                    ReadingResponse.model_validate(response)
                    self.assertEqual(response["metadata"]["card_combinations"], contexts[0]["card_combinations"])
                self.assertEqual(contexts[0]["card_combinations"], contexts[1]["card_combinations"])
            finally:
                await service.close()


if __name__ == "__main__":
    unittest.main()
