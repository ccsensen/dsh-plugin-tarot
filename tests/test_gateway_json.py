import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from tarot.config import Settings
from tarot.llm import DeepSeek, ModelOutputError, safe_output_failure


class GatewayJsonTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.model = DeepSeek(Settings(api_key="fake", structured_json_gateway=True))
        self.addAsyncCleanup(self.model.close)
        self.create = AsyncMock()
        self.model.client.chat.completions.create = self.create
        self.context = {"facts": {}, "knowledge": {}}

    def reply(self, reason, content):
        choice = SimpleNamespace(finish_reason=reason, message=SimpleNamespace(content=content))
        self.create.return_value = SimpleNamespace(model="fake", usage=None, id="test", choices=[choice])

    async def test_gateway_reserves_budget_for_json(self):
        self.reply("stop", "{}")
        await self.model.generate(self.context)
        req = self.create.await_args.kwargs
        self.assertNotIn("reasoning_effort", req)
        self.assertEqual(req["extra_body"]["thinking"]["type"], "disabled")
        self.assertEqual(req["response_format"]["type"], "json_object")
        self.assertIn("紧凑输出", req["messages"][0]["content"])

    async def test_truncated_even_if_parseable(self):
        self.reply("length", "{}")
        with self.assertRaises(ModelOutputError) as caught:
            await self.model.generate(self.context)
        self.assertEqual(safe_output_failure(caught.exception)["code"], "MODEL_OUTPUT_TRUNCATED")
        self.assertIn("缩短", str(caught.exception))

    async def test_malformed_and_non_object_rejected(self):
        for text in ("{", "[]"):
            self.reply("stop", text)
            with self.assertRaises(ModelOutputError) as caught:
                await self.model.generate(self.context)
            self.assertEqual(safe_output_failure(caught.exception)["code"], "MODEL_RESPONSE_INVALID")
