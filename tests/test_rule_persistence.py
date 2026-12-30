"""Exercise real draws and SQLite with controlled model outcomes."""
import asyncio
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from tarot.config import Settings
from tarot.knowledge import Knowledge
from tarot.models import PrepareInput, ReadingInput, ReadingResponse, RetryInput
from tarot.service import Service
from tarot.store import Store


class RulePersistenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.store = Store(root / "test.sqlite3")
        self.model = AsyncMock()
        self.service = Service(Settings(data_home=root, report_version="2.0"),
                               self.store, Knowledge(), self.model)
        self.addAsyncCleanup(self.service.close)
        self.host = dict(profile_id="local", session_id="test", source_event_id="a", call_id="a")
        reading = ReadingInput(question="如何推进工作？", template_id="situation_obstacle_advice")
        self.rid = self.service.prepare(PrepareInput(host=self.host, reading=reading))["request_id"]

    async def execute(self):
        result = await self.service.execute(self.rid, "local", 120000)
        ReadingResponse.model_validate(result)
        return result

    def assert_rules(self, result):
        meta = result["metadata"]
        self.assertEqual(meta["calculation_status"], "succeeded")
        self.assertEqual([(l["positions"], l["relation"]) for l in meta["card_combinations"]["links"]],
                         [([1, 2], "制约"), ([2, 3], "缓解"), ([1, 3], "支持")])
        self.assertIn("centers", meta["element_analysis"])
        self.assertEqual(len(meta["orientation_analysis"]["cards"]), 3)
        self.assertIn("analysis_features", meta)
        self.assertFalse({"facts", "knowledge", "previous_reports", "context"} & meta.keys())

    async def test_timeout_and_retry(self):
        async def generate(context, repair):
            current = self.service.result(self.rid, "local")
            self.assertEqual(current["status"], "running")
            self.assert_rules(current)
            self.assertFalse(self.store.save_rule_metadata(self.rid, current["interpretation_id"], {}))
            raise TimeoutError
        self.model.generate.side_effect = generate
        first = await self.execute()
        self.assertEqual(first["status"], "timed_out", first["error"])
        self.assert_rules(first)
        self.assertIsNone(first["report"])
        self.assertFalse(self.store.finish(self.rid, "succeeded"))
        retry = self.service.retry(first["cast_id"], RetryInput(
            host={**self.host, "call_id": "b", "source_event_id": "b"}, attempt_id=first["interpretation_id"]))
        self.rid = retry["request_id"]
        self.model.generate.side_effect = RuntimeError("private")
        second = await self.execute()
        self.assertEqual(second["status"], "failed")
        self.assertEqual(first["facts"], second["facts"])
        self.assertNotEqual(first["interpretation_id"], second["interpretation_id"])
        self.assert_rules(second)
        self.assertEqual(self.service.result(first["request_id"], "local"), first)

    async def test_invalid_output(self):
        self.model.generate.side_effect = ValueError("invalid")
        result = await self.execute()
        self.assertEqual(result["error"]["code"], "INVALID_MODEL_OUTPUT")
        self.assert_rules(result)

    async def test_cancellation(self):
        self.model.generate.side_effect = asyncio.CancelledError
        result = await self.execute()
        self.assertEqual(result["status"], "cancelled")
        self.assert_rules(result)

    async def test_recovery(self):
        async def interrupt(context, repair):
            Store(self.store.path).recover()
            raise TimeoutError
        self.model.generate.side_effect = interrupt
        result = await self.execute()
        self.assertEqual(result["status"], "interrupted")
        self.assert_rules(result)

    async def test_partial(self):
        with patch("tarot.service.analyze_orientation", side_effect=ValueError):
            result = await self.execute()
        self.assertEqual(result["metadata"]["calculation_status"], "partial")
        self.assertIn("card_combinations", result["metadata"])
        self.assertNotIn("orientation_analysis", result["metadata"])
        self.model.generate.assert_not_awaited()

    async def test_failed_calculation(self):
        with patch("tarot.service.analyze_combinations", side_effect=ValueError):
            result = await self.execute()
        self.assertEqual(result["metadata"]["calculation_status"], "failed")
        self.model.generate.assert_not_awaited()

    async def test_write_failure(self):
        with patch.object(self.store, "save_rule_metadata", side_effect=sqlite3.OperationalError):
            result = await self.execute()
        self.assertEqual(result["error"]["code"], "STORAGE_UNAVAILABLE")
        self.model.generate.assert_not_awaited()
