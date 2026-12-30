import json
import os
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock,patch

from tests.example_text import CASES
from tarot.errors import DomainError
from tarot.local_report import LocalReport
from tarot.plugin import dispatch
from tarot.store import digest


class LocalPluginTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / digest("local") / "history.sqlite3"
        self.enterContext(patch.dict(os.environ, {"TAROT_PLUGIN_MODE":"local",
                                                   "TAROT_PLUGIN_DATA_DIR":folder.name}))
        self.question = {"question":"我的工作现状如何改善？"}

    async def call(self, args, turn="one", name="tarot_read_v1"):
        return await dispatch({"name":name, "profile":"local","turn":turn,"args":args})

    async def test_session_metadata_and_history_are_bound_to_the_selected_request(self):
        async def run(args, turn, session="abc", tool="tarot_read_v1"):
            return await dispatch({"name":tool, "profile":f'dsh/["local","{session}"]',
                                   "turn":turn, "args":args, "call_id":turn,
                                   "source":args.get("question", "")})

        first = await run(self.question, "req-1")
        meta = first["result"]["original_json"]["metadata"]
        self.assertEqual(meta["session_id"], "abc")
        self.assertEqual(meta["source"], "current_conversation")
        self.assertEqual(meta["product_request_id"], "req-1")
        self.assertEqual(first["conversation_id"], "abc")
        self.assertNotIn("_request_hash", meta)
        with self.assertRaises(DomainError) as err:
            await run({"question":"换一个问题"}, "req-1")
        self.assertEqual(err.exception.code, "CALL_CONFLICT")
        follow = dict(question="我还可以做什么？", followup_cast_id=first["chart_id"])
        second = await run(follow, "req-2")
        self.assertEqual(first["chart_id"], second["chart_id"])
        replay = await run(follow, "req-2")
        history = replay["result"]["frontend_json"]["interpretation_history"]
        self.assertEqual([r["request_id"] for r in history], ["req-2", "req-1"])
        self.assertEqual([r["question"] for r in history], [follow["question"], self.question["question"]])
        old = await run({"record_id":first["record_id"]}, "read", tool="tarot__result_read")
        self.assertEqual(old["result"], first["result"])
        for args in (follow, dict(self.question, parent_cast_id=first["chart_id"], recast_reason="确认重抽")):
            with self.assertRaises(DomainError) as missing:
                await run(args, "req-3", "another")
            self.assertEqual((missing.exception.code, missing.exception.status), ("TAROT_CAST_NOT_FOUND", 404))

    async def test_legacy_same_spread_cache_and_scoped_periods(self):
        first = await self.call(self.question)
        self.assertIsNone(first["result"]["original_json"]["metadata"]["session_id"])
        reuse = await self.call(dict(question="我的学习现状如何改善？"), "two")
        self.assertEqual(reuse["chart_id"], first["chart_id"])
        self.assertEqual(reuse["result"]["original_json"]["metadata"]["reuse_reason"], "spread_cache")
        for months in (3, 6):
            period = await self.call(dict(self.question, time_range={"months":months}), str(months))
            self.assertNotEqual(period["chart_id"], first["chart_id"])
            first = period

    async def test_expiry_and_history(self):
        first = await self.call(self.question)
        cast = first["chart_id"]
        follow = {"question":"还能怎么做？","followup_cast_id":cast}
        with sqlite3.connect(self.db) as db:
            stamp = db.execute("SELECT created FROM casts WHERE id=?",(cast,)).fetchone()[0]
        with patch("time.time",return_value=stamp+3599):
            last = await self.call(follow,"before")
            self.assertEqual(last["chart_id"],cast)
        with patch("time.time",return_value=stamp+3600):
            with self.assertRaises(DomainError) as err:
                await self.call(follow,"after")
            self.assertEqual(err.exception.code,"TAROT_FOLLOWUP_EXPIRED")
            row = await self.call({"record_id":first["record_id"]},name="tarot__result_read")
            self.assertEqual(row["chart_id"],cast)
            new = await self.call(self.question,"fresh")
            self.assertNotEqual(new["chart_id"],cast)

    async def test_failed_generation_preserves_calculation_and_retry(self):
        with patch.object(LocalReport,"generate",new=AsyncMock(side_effect=TimeoutError)):
            failed = await self.call(self.question)
        old = failed["result"]["original_json"]
        self.assertNotEqual(old["status"],"succeeded")
        self.assertIsNone(old["report"])
        self.assertEqual(old["metadata"]["calculation_status"],"succeeded")
        retry = await self.call({"record_id":failed["record_id"]},"retry","tarot__retry")
        selection = retry["additional_analysis"]["analysis"]["spread_selection"]
        self.assertEqual(selection["actual_template_id"], old["facts"]["reading"]["template_id"])
        self.assertNotIn("spread_selection", retry["result"]["original_json"]["metadata"])
        new = retry["result"]["original_json"]
        self.assertEqual(new["status"],"succeeded")
        self.assertEqual(old["facts"],new["facts"])
        self.assertNotEqual(new["interpretation_id"],old["interpretation_id"])
        self.assertEqual(len((await self.call({},name="tarot__history"))["items"]),1)

    async def test_invalid_setup_does_not_draw(self):
        with patch.dict(os.environ, {"TAROT_PLUGIN_MODE":"model","TAROT_PLUGIN_BASE_URL":"",
                                     "TAROT_PLUGIN_API_KEY":"","TAROT_PLUGIN_MODEL":""}):
            with self.assertRaises(DomainError) as err:
                await self.call(self.question)
            self.assertEqual(err.exception.code,"MODEL_NOT_CONFIGURED")
        self.assertFalse((await self.call({},name="tarot__history"))["items"])

    async def test_plain_question_keeps_actual_spread_and_records_suggestion(self):
        first = await self.call(self.question)
        extra = first["additional_analysis"]
        selected = extra["analysis"]["spread_selection"]
        self.assertEqual(selected["template_id"], "situation_obstacle_advice")
        self.assertEqual(selected["actual_template_id"], "celtic_10")
        original = first["result"]["original_json"]
        self.assertEqual(original["facts"]["spread"]["template_id"], "celtic_10")
        self.assertNotIn("spread_selection", original["metadata"])
        self.assertNotIn("spread_suggestion", original["metadata"])
        self.assertNotIn("spread_selection", first["result"]["frontend_json"]["overview"])
        back = await self.call({"record_id":first["record_id"]}, name="tarot__result_read")
        self.assertEqual(back["additional_analysis"], extra)
        self.assertEqual(back["result"], first["result"])
        self.assertNotIn("additional_analysis", original["metadata"])
        unclear = await self.call({"question":CASES["spread_ambiguous_options"]}, "unclear")
        self.assertTrue(unclear["additional_analysis"]["analysis"]["spread_selection"]["requires_clarification"])

    async def test_unscoped_options_recommend_without_replacing_the_actual_spread(self):
        args = dict(question="我应该怎么做？", option_a="留在公司", option_b="跳槽")
        first = await self.call(args)
        original = first["result"]["original_json"]
        facts = original["facts"]
        self.assertEqual(facts["reading"]["template_id"], "celtic_10")
        self.assertEqual(len(facts["cards"]), 10)
        selected = first["additional_analysis"]["analysis"]["spread_selection"]
        self.assertEqual(selected["template_id"], "decision_ab_5")
        self.assertEqual(selected["actual_template_id"], "celtic_10")
        for key in ("option_a", "option_b"):
            self.assertEqual(facts["reading"][key], args[key])
            self.assertEqual(selected[key], args[key])
        self.assertNotIn("spread_selection", original["metadata"])
        self.assertNotIn("spread_selection", first["result"]["frontend_json"]["overview"])
        again = await self.call({"record_id": first["record_id"]}, name="tarot__result_read")
        self.assertEqual(again, first)
        follow = await self.call(dict(question="建议如何执行？", followup_cast_id=first["chart_id"]), "follow")
        self.assertEqual(follow["chart_id"], first["chart_id"])
        self.assertEqual(follow["result"]["original_json"]["facts"]["cards"], facts["cards"])

        recast = await self.call(dict(question=args["question"], parent_cast_id=first["chart_id"],
                                      recast_reason="确认重抽"), "recast")
        self.assertNotEqual(recast["chart_id"], first["chart_id"])
        self.assertEqual(recast["result"]["original_json"]["facts"]["reading"]["template_id"], "celtic_10")
        self.assertEqual(recast["additional_analysis"]["analysis"]["spread_selection"]["template_id"], "decision_ab_5")

    async def test_explicit_comparison_and_scoped_options_still_draw_five_cards(self):
        args = dict(question="我应该怎么做？", option_a="留在公司", option_b="跳槽")
        for turn, extra in (("named", {"template_id": "decision_ab_5"}),
                            ("scoped", {"time_range": {"months": 3}})):
            result = await self.call({**args, **extra}, turn)
            facts = result["result"]["original_json"]["facts"]
            self.assertEqual(facts["reading"]["template_id"], "decision_ab_5")
            self.assertEqual(len(facts["cards"]), 5)

    async def test_old_spread_selection_remains_readable(self):
        first = await self.call(self.question)
        old = {"template_id": "celtic_10", "reason": "沿用原选阵逻辑"}
        with sqlite3.connect(self.db) as db:
            info = json.loads(db.execute("SELECT info FROM requests WHERE record=?", (first["record_id"],)).fetchone()[0])
            info["spread_selection"] = old
            info.pop("additional_analysis")
            db.execute("UPDATE requests SET info=? WHERE record=?", (json.dumps(info), first["record_id"]))
        back = await self.call({"record_id": first["record_id"]}, name="tarot__result_read")
        self.assertEqual(back["result"]["original_json"]["metadata"]["spread_selection"], old)
        self.assertEqual(back["result"]["frontend_json"]["overview"]["spread_selection"], old)

    async def test_empty_history_followup_uses_normal_selection_and_retries(self):
        text = "接着上次的牌阵，还要注意什么？"
        request = dict(name="tarot_read_v1", profile="dsh/empty", turn="first", call_id="one",
                       source=text, args=dict(question=text, template_id="past_present_future"))
        result = await dispatch(request)
        metadata = result["result"]["original_json"]["metadata"]
        self.assertFalse(metadata["reused"])
        self.assertEqual(metadata["reuse_reason"], "new_cast")
        self.assertEqual(result["result"]["original_json"]["facts"]["reading"]["template_id"],
                         "past_present_future")
        retry = await dispatch(request)
        self.assertEqual(retry["record_id"], result["record_id"])
        follow = "接着上次的牌阵，第二张牌意味着什么？"
        second = await dispatch(dict(request, source=follow, args=dict(question=follow),
                                     turn="second", call_id="two"))
        self.assertEqual(second["chart_id"], result["chart_id"])
        self.assertEqual(second["result"]["original_json"]["metadata"]["reuse_reason"], "implicit_followup")

    async def test_empty_history_does_not_replace_named_or_forbidden_draws(self):
        first = await self.call(self.question)
        text = "请继续原牌阵，还要注意什么？"
        for source, extra, expected in (
            (text, dict(followup_cast_id=first["chart_id"]), "TAROT_CAST_NOT_FOUND"),
            (text + first["chart_id"], {}, "TAROT_CAST_NOT_FOUND"),
            ("不要重新抽牌，继续原牌阵，第二张牌意味着什么？", {}, "TAROT_FOLLOWUP_REQUIRED"),
        ):
            with self.subTest(source=source), self.assertRaises(DomainError) as caught:
                await dispatch(dict(name="tarot_read_v1", profile="dsh/another", turn="one",
                                    source=source, args=dict(question=source, **extra)))
            self.assertEqual(caught.exception.code, expected)
        history = await dispatch(dict(name="tarot__history", profile="dsh/another", turn="list", args={}))
        self.assertEqual(history["items"], [])

    async def test_expired_history_never_falls_through_to_a_new_draw(self):
        text = "接着上次的牌阵，还要注意什么？"
        request = dict(name="tarot_read_v1", profile="dsh/expired", turn="one",
                       source=self.question["question"], args=self.question)
        first = await dispatch(request)
        with patch("tarot.plugin.time.time", return_value=4102444800), self.assertRaises(DomainError) as caught:
            await dispatch(dict(request, turn="two", source=text, args=dict(question=text)))
        self.assertEqual(caught.exception.code, "TAROT_FOLLOWUP_EXPIRED")
        history = await dispatch(dict(name="tarot__history", profile="dsh/expired", turn="list", args={}))
        self.assertEqual([r["cast_id"] for r in history["items"]], [first["chart_id"]])

    async def test_expired_target_is_not_replaced_by_a_different_live_spread(self):
        profile = "dsh/expired-and-live"
        async def ask(at, turn, question, **args):
            with patch("tarot.plugin.time.time", return_value=1800000000 + at):
                return await dispatch(dict(name="tarot_read_v1", profile=profile, turn=turn,
                                           args=dict(question=question, **args), source=question))

        first = await ask(0, "a", "感情现状如何？", template_id="relationship_7")
        second = await ask(1800, "b", "换个问题，项目进度如何？", template_id="past_present_future")
        again = await ask(3500, "a2", "继续原牌阵，第二张牌意味着什么？",
                          followup_cast_id=first["chart_id"])
        self.assertEqual(again["chart_id"], first["chart_id"])
        # The last interpretation concerned A. Its TTL still starts at the draw.
        for label in ("", "关系阵", "感情现状如何", "relationship_7", first["chart_id"]):
            with self.subTest(label=label), self.assertRaises(DomainError) as error:
                await ask(3600, "expired-" + label, f"继续原牌阵，{label} 第二张牌意味着什么？")
            self.assertEqual(error.exception.code, "TAROT_FOLLOWUP_EXPIRED")

        history = await dispatch(dict(name="tarot__history", profile=profile, turn="list", args={}))
        self.assertCountEqual([row["cast_id"] for row in history["items"]],
                              [first["chart_id"], second["chart_id"]])
        valid = await ask(3700, "b2", "继续原牌阵，past_present_future 的第二张牌意味着什么？")
        self.assertEqual(valid["chart_id"], second["chart_id"])
        with self.assertRaises(DomainError) as error:
            await ask(3800, "old", "继续原牌阵，关系阵的第二张牌意味着什么？")
        self.assertEqual(error.exception.code, "TAROT_FOLLOWUP_EXPIRED")
        self.assertEqual((await ask(3900, "b3", "继续原牌阵，还要注意什么？"))["chart_id"],
                         second["chart_id"])

    async def test_expired_host_followup_does_not_override_a_named_live_local_spread(self):
        request = dict(name="tarot_read_v1", profile="dsh/mixed", turn="draw", source="项目如何推进？",
                       args=dict(question="项目如何推进？", template_id="past_present_future"))
        with patch("tarot.plugin.time.time", return_value=1800000000):
            live = await dispatch(request)
        old = dict(cast_id="cast_" + "a"*32, template_id="relationship_7", question="感情现状如何？",
                   expires=1800000100000, last_used=1800000050)
        with patch("tarot.plugin.time.time", return_value=1800000150):
            for label in ("", "关系阵", "感情现状如何", "relationship_7"):
                text = f"继续原牌阵，{label}还要注意什么？"
                with self.subTest(label=label), self.assertRaises(DomainError) as error:
                    await dispatch(dict(request, turn="test-"+label, source=text,
                                        args=dict(question=text), host_history=[old]))
                self.assertEqual(error.exception.code, "TAROT_FOLLOWUP_EXPIRED")
            text = "继续原牌阵，项目如何推进还要注意什么？"
            valid = await dispatch(dict(request, turn="valid", source=text,
                                        args=dict(question=text), host_history=[old]))
            self.assertEqual(valid["chart_id"], live["chart_id"])

    async def test_original_question_disambiguates_an_expired_draw_of_the_same_template(self):
        async def ask(at, text):
            with patch("tarot.plugin.time.time", return_value=1800000000 + at):
                return await dispatch(dict(name="tarot_read_v1", profile="dsh/same-template",
                                           turn=str(at), source=text,
                                           args=dict(question=text, template_id="relationship_7")))
        first = await ask(0, "感情现状如何？")
        second = await ask(3700, "换个问题，如何改善沟通？")
        self.assertNotEqual(first["chart_id"], second["chart_id"])
        with self.assertRaises(DomainError) as error:
            await ask(3800, "继续原牌阵，感情现状如何这次关系阵的第二张牌意味着什么？")
        self.assertEqual(error.exception.code, "TAROT_FOLLOWUP_EXPIRED")

    async def test_one_session_can_reuse_only_an_unambiguous_active_spread(self):
        async def submit(question, turn, **args):
            return await dispatch({"name":"tarot_read_v1", "profile":"dsh/test", "turn":turn,
                                   "args":{"question":question, **args}, "source":question})
        first = await submit("项目如何推进？", "one")
        again = await submit("继续原牌阵，下一步该怎么做？", "two")
        self.assertEqual(again["chart_id"], first["chart_id"])
        changed = await submit("换个问题，下一步工作怎么推进？", "three")
        self.assertEqual(changed["chart_id"], first["chart_id"])
        check = changed["additional_analysis"]["analysis"]["reuse_check"]
        self.assertEqual(check["reason"], "spread_cache")
        self.assertFalse(check["same_matter"])
        self.assertEqual(check["recommendation"], "draw_new")
        other = await submit("换个问题，感情现状如何？", "different", template_id="relationship_7")
        self.assertNotEqual(other["chart_id"], first["chart_id"])
        with self.assertRaises(DomainError) as caught:
            await submit("继续原牌阵，还要注意什么？", "four")
        self.assertEqual(caught.exception.code, "TAROT_FOLLOWUP_REQUIRED")

        by_name = await submit("继续原牌阵，关系阵的第二张牌意味着什么？", "five")
        self.assertEqual(by_name["chart_id"], other["chart_id"])
        by_question = await submit("接着上次的牌阵，项目如何推进？还要注意什么？", "six")
        self.assertEqual(by_question["chart_id"], first["chart_id"])
        by_template = await submit("接着上次的牌阵，relationship_7 的第二张牌意味着什么？", "seven")
        self.assertEqual(by_template["chart_id"], other["chart_id"])

    async def test_implicit_followup_requires_a_reference_to_the_cards(self):
        for template in ("relationship_7", "situation_obstacle_advice"):
            async def ask(text, turn, **args):
                return await dispatch({"name": "tarot_read_v1", "profile": "dsh/" + template,
                                       "turn": turn, "source": text, "args": {"question": text, **args}})
            first = await ask("这件事情如何发展？", "first", template_id=template)
            explicit = await ask("第二张牌意味着什么？", "second")
            self.assertEqual(explicit["chart_id"], first["chart_id"])
            generic = await ask("当前最重要的突破口是什么？", "third")
            self.assertNotEqual(generic["chart_id"], first["chart_id"])
            self.assertEqual(generic["result"]["original_json"]["facts"]["reading"]["template_id"], "celtic_10")

    async def test_inferred_period_does_not_modify_or_overflow_legacy_context(self):
        args = dict(question="未来三个月项目如何发展？", context="甲" * 8000, template_id="celtic_10")
        result = await self.call(args)
        reading = result["result"]["original_json"]["facts"]["reading"]
        self.assertEqual(reading["context"], args["context"])
        self.assertNotIn("time_range", reading)
        self.assertEqual(result["additional_analysis"]["analysis"]["time_range"]["months"], 3)
        back = await self.call({"record_id": result["record_id"]}, name="tarot__result_read")
        self.assertEqual(back, result)
        with self.assertRaises(DomainError) as exc:
            await self.call(dict(args, time_range={"months": 3}), "explicit-long")
        self.assertEqual(exc.exception.code, "INVALID_INPUT")
        scoped = await self.call(dict(args, context="项目背景", time_range={"months": 3}), "explicit")
        draft = scoped["result"]["original_json"]["facts"]["reading"]
        self.assertIn("【观察范围】", draft["context"])
        self.assertEqual(draft["time_range"]["months"], 3)

    async def test_all_six_spreads(self):
        cases = [
            (CASES["spread_advice"], "situation_obstacle_advice",3),
            (CASES["spread_timeline"],"past_present_future",3),
            (CASES["spread_relationship"],"relationship_7",7),
            (CASES["spread_choice"],"decision_ab_5",5),
            (CASES["spread_project"],"celtic_10",10),
            (CASES["spread_reflection"],"sephiroth_10",10),
        ]
        for q,template,count in cases:
            with self.subTest(template=template):
                result = await self.call(dict(question=q,time_range={"months":3}),turn=template)
                original = result["result"]["original_json"]
                self.assertEqual(original["status"],"succeeded")
                selected = result["additional_analysis"]["analysis"]["spread_selection"]
                self.assertEqual(selected["template_id"], template)
                self.assertEqual(selected["actual_template_id"], template)
                self.assertNotIn("spread_selection", original["metadata"])
                self.assertNotIn("spread_selection", result["result"]["frontend_json"]["overview"])
                cards = original["facts"]["cards"]
                self.assertEqual(len(set(row["card_id"] for row in cards)),count)
                self.assertEqual(len(original["report"]["per_card"]),count)
                self.assertEqual(len(original["metadata"]["orientation_analysis"]["cards"]),count)
                self.assertTrue(original["metadata"]["card_combinations"]["links"])

    async def test_no_write_on_incomplete_or_conflicting_input(self):
        for args in [{"question":CASES["spread_ambiguous_options"],"time_range":{"months":3}},
                     {"question":"未来三个月我的趋势如何？","time_range":{"months":6}},
                     {"question":"两个方案怎么选？","option_a":"进修","option_b":"进修"},
                     {"question":"如何选择？","option_a":"进修"},
                     {"question":"如何选择？","template_id":"decision_ab_5"},
                     {"question":"如何选择？","template_id":"celtic_10","option_a":"进修","option_b":"工作"}]:
            with self.assertRaises(DomainError):
                await self.call(args)
        self.assertFalse((await self.call({},name="tarot__history"))["items"])
