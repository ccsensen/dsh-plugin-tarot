"""TR2: validate the completed draw, including results from earlier service versions."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from tarot.config import Settings
from tarot.errors import DomainError
from tarot.knowledge import Knowledge
from tarot.models import FollowupInput, PrepareInput, ReadingInput, ReadingResponse, RetryInput
from tarot.service import Service
from tarot.store import Store, digest, encode


class CastIntegrityTests(IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = Store(root / "tarot.sqlite3")
        self.model = AsyncMock()
        self.model.generate.side_effect = TimeoutError
        self.service = Service(Settings(data_home=root), self.store, Knowledge(), self.model)
        self.addAsyncCleanup(self.service.close)
        self.reading = ReadingInput(question="展览筹备如何推进？", template_id="situation_obstacle_advice")

    @staticmethod
    def host(event):
        return dict(profile_id="local", session_id="test", source_event_id=event, call_id=event)

    def prepare(self, event, reading=None):
        return self.service.prepare(PrepareInput(host=self.host(event), reading=reading or self.reading))

    async def execute(self, request):
        result = await self.service.execute(request["request_id"], "local", 120000)
        ReadingResponse.model_validate(result)
        return result

    def counts(self):
        with self.store.connect() as db:
            return tuple(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                         for table in ("operations", "casts", "attempts"))

    def test_all_supported_templates_match_their_own_pack(self):
        for profile in ("rws-gd-v1",):
            pack = self.service.knowledge_for(profile)
            for template in pack.pack["spreads"]:
                with self.subTest(profile=profile, template=template):
                    options = dict(option_a="线下售票", option_b="网络票务") if template == "decision_ab_5" else {}
                    reading = ReadingInput(question="展览筹备如何推进？", deck_profile=profile,
                                           template_id=template, **options).model_dump()
                    facts = pack.draw("test", reading)
                    pack.validate_cast("test", reading, facts)

    async def test_duplicate_before_insert_is_terminal_and_idempotent(self):
        original = Knowledge.draw
        draws = []

        def duplicate(pack, cast_id, reading):
            facts = original(pack, cast_id, reading)
            cards = facts["cards"]
            cards[1]["card_id"] = cards[0]["card_id"]
            cards[0]["orientation"], cards[1]["orientation"] = "upright", "reversed"
            draws.append(cast_id)
            return facts

        with patch.object(Knowledge, "draw", duplicate):
            op = self.prepare("duplicate")
            result = await self.execute(op)
            self.assertEqual("failed", result["status"])
            self.assertEqual("INVALID_SPREAD", result["error"]["code"])
            self.assertIn("重复", result["error"]["message"])
            for key in ("cast_id", "interpretation_id", "report", "facts"):
                self.assertIsNone(result[key])
            self.assertEqual("new_request", result["recovery"]["action"])
            self.assertEqual(result, self.prepare("duplicate"))
            self.assertEqual(result, await self.execute(op))
        self.assertEqual(1, len(draws))
        self.assertEqual((1, 0, 0), self.counts())
        self.assertEqual([], self.store.history("local")["items"])
        self.model.generate.assert_not_awaited()

    async def test_corrupt_draw_matrix(self):
        original = Knowledge.draw
        reading = self.reading.model_copy(update={"orientation_policy": "upright_only"})
        mutations = {
            "missing": lambda r: r["cards"].pop(),
            "extra": lambda r: r["cards"].append(r["cards"][0]),
            "order": lambda r: r["cards"].reverse(),
            "bool": lambda r: r["cards"][0].update(position=True),
            "position": lambda r: r["cards"][1].update(position=1),
            "outside": lambda r: r["cards"][2].update(position=4),
            "role": lambda r: r["cards"][1].update(position_name="建议"),
            "unknown": lambda r: r["cards"][0].update(card_id="unknown"),
            "name": lambda r: r["cards"][0].update(name="错误"),
            "policy": lambda r: r["cards"][2].update(orientation="reversed"),
            "orientation": lambda r: r["cards"][1].update(orientation="unknown"),
            "reading": lambda r: r["reading"].update(orientation_policy="mixed_50_50"),
            "cast": lambda r: r.update(cast_id="other"),
            "deck": lambda r: r["versions"].update(deck="unknown"),
            "version": lambda r: r["versions"].update(spread="unknown"),
            "knowledge": lambda r: r["versions"].update(knowledge="unknown"),
            "template": lambda r: r["spread"].update(template_id="past_present_future"),
            "template_position": lambda r: r["spread"]["positions"][0].update(index=True),
        }
        for event, change in mutations.items():
            def bad_draw(pack, cast_id, payload):
                facts = original(pack, cast_id, payload)
                change(facts)
                return facts

            with self.subTest(event=event), patch.object(Knowledge, "draw", bad_draw):
                result = await self.execute(self.prepare(event, reading))
                self.assertEqual("failed", result["status"])
                self.assertEqual("INVALID_SPREAD", result["error"]["code"])
        self.assertEqual((len(mutations), 0, 0), self.counts())
        self.model.generate.assert_not_awaited()

    def legacy_cast(self, event, created, invalid=False):
        # Simulate the previous store, including a correct hash of already-invalid facts.
        rid = self.prepare(event)["request_id"]
        cid, aid = "cast_" + event, "attempt_" + event
        facts = self.service.knowledge.draw(cid, self.reading.model_dump())
        if invalid:
            facts["cards"][1]["card_id"] = facts["cards"][0]["card_id"]
        with self.store.connect(write=True) as db:
            db.execute("INSERT INTO casts VALUES(?,?,?,?,?)", (cid, "local", created, encode(facts), digest(facts)))
            db.execute("UPDATE operations SET state='failed', cast_id=?, attempt_id=? WHERE id=?", (cid, aid, rid))
            db.execute("INSERT INTO attempts(id,request_id,cast_id,state,created) VALUES(?,?,?,'failed',?)",
                       (aid, rid, cid, created))
        return cid, aid, rid

    def test_legacy_invalid_cannot_be_reused_or_hide_valid_history(self):
        older, _, _ = self.legacy_cast("older", 1)
        cid, aid, rid = self.legacy_cast("invalid", 2, invalid=True)
        newer, _, _ = self.legacy_cast("newer", 3)
        self.legacy_cast("invalid_newest", 4, invalid=True)
        followup = FollowupInput(host=self.host("followup"), question="原阵的阻碍是什么？")
        retry = RetryInput(host=self.host("retry"), attempt_id=aid)
        recast = self.reading.model_copy(update=dict(parent_cast_id=cid, recast_reason="场地调整"))
        for read in (lambda: self.service.followup(cid, followup),
                     lambda: self.service.retry(cid, retry),
                     lambda: self.prepare("recast", recast),
                     lambda: self.service.get_cast(cid, "local"),
                     lambda: self.service.result(rid, "local")):
            with self.assertRaises(DomainError) as raised:
                read()
            self.assertEqual("INVALID_SPREAD", raised.exception.code)
        first = self.store.history("local", limit=1)
        self.assertEqual([newer], [r["cast_id"] for r in first["items"]])
        self.assertIsNotNone(first["next_cursor"])
        second = self.store.history("local", limit=1, cursor=first["next_cursor"])
        self.assertEqual([older], [r["cast_id"] for r in second["items"]])
        self.assertIsNone(second["next_cursor"])
        self.assertEqual((4, 4, 4), self.counts())
        self.model.generate.assert_not_awaited()
