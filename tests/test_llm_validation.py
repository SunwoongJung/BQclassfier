from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bq_tagging.config import Settings
from bq_tagging.llm_client import LLMCallError, OpenAICompatibleLLM, parse_json_model
from bq_tagging.models import BQNode, IntermediateResponse


def api_response(content: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


class FakeCompletions:
    def __init__(self, contents: list[str]):
        self.contents = iter(contents)
        self.calls = 0
        self.last_kwargs = None

    async def create(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        return api_response(next(self.contents))


class FakeClient:
    def __init__(self, contents: list[str]):
        self.completions = FakeCompletions(contents)
        self.chat = SimpleNamespace(completions=self.completions)


class LLMValidationTests(unittest.IsolatedAsyncioTestCase):
    def test_removes_json_code_fence(self) -> None:
        parsed = parse_json_model(
            '```json\n{"results":[{"bqdomain_key":"A","relevance_score":0.8}]}\n```',
            IntermediateResponse,
        )
        self.assertEqual(parsed.results[0].bqdomain_key, "A")

    async def test_retries_malformed_json_and_deduplicates_allowed_keys(self) -> None:
        client = FakeClient(
            [
                "not json",
                '{"results":['
                '{"bqdomain_key":"A","relevance_score":0.4},'
                '{"bqdomain_key":"A","relevance_score":0.9},'
                '{"bqdomain_key":"UNKNOWN","relevance_score":1.0}]}'
            ]
        )
        settings = Settings(
            llm_model_intermediate="model",
            llm_max_retries=1,
            min_chunk_text_length=1,
        )
        llm = OpenAICompatibleLLM(settings, client=client)
        node = BQNode("A", None, "Area", depth=1, path=("Area",))
        with patch("bq_tagging.llm_client.asyncio.sleep", new=AsyncMock()):
            result = await llm.select_children("text", [node])
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(result.value.results), 1)
        self.assertEqual(result.value.results[0].relevance_score, 0.9)

    async def test_exhausted_invalid_json_raises_typed_error(self) -> None:
        client = FakeClient(["bad"])
        settings = Settings(llm_model_intermediate="model", llm_max_retries=0)
        llm = OpenAICompatibleLLM(settings, client=client)
        node = BQNode("A", None, "Area", depth=1, path=("Area",))
        with self.assertRaises(LLMCallError) as context:
            await llm.select_children("text", [node])
        self.assertEqual(context.exception.attempts, 1)

    async def test_optional_reasoning_effort_is_forwarded(self) -> None:
        client = FakeClient(['{"results":[]}'])
        settings = Settings(
            llm_model_intermediate="model",
            llm_reasoning_effort="none",
            llm_max_retries=0,
        )
        llm = OpenAICompatibleLLM(settings, client=client)
        node = BQNode("A", None, "Area", depth=1, path=("Area",))
        await llm.select_children("text", [node])
        self.assertEqual(client.completions.last_kwargs["reasoning_effort"], "none")


if __name__ == "__main__":
    unittest.main()
