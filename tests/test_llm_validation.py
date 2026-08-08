from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bq_tagging.config import Settings
from bq_tagging.llm_client import LLMCallError, OpenAICompatibleLLM, parse_json_model
from bq_tagging.models import BQLeaf, IntermediateResponse


def api_response(content: str, finish_reason: str = "stop"):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
                finish_reason=finish_reason,
            )
        ],
        usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
    )


class FakeCompletions:
    def __init__(self, contents: list[str]):
        self.contents = iter(contents)
        self.calls = 0
        self.last_kwargs = None
        self.call_kwargs = []
        self.finish_reason = "stop"

    async def create(self, **kwargs):
        self.calls += 1
        self.last_kwargs = kwargs
        self.call_kwargs.append(kwargs)
        return api_response(next(self.contents), self.finish_reason)


class FakeClient:
    def __init__(self, contents: list[str]):
        self.completions = FakeCompletions(contents)
        self.chat = SimpleNamespace(completions=self.completions)


class FakeRateLimitError(Exception):
    status_code = 429


class RateLimitedCompletions:
    async def create(self, **kwargs):
        raise FakeRateLimitError("too many requests")


class LLMValidationTests(unittest.IsolatedAsyncioTestCase):
    async def test_connection_checks_both_model_roles(self) -> None:
        client = FakeClient(
            [
                '{"results":[]}',
                '{"results":[]}',
            ]
        )
        settings = Settings(
            llm_model_intermediate="intermediate-model",
            llm_model_leaf="leaf-model",
            llm_max_retries=0,
        )
        llm = OpenAICompatibleLLM(settings, client=client)
        with self.assertLogs("bq_tagging.llm_client", level="INFO") as logs:
            await llm.test_connection()
        self.assertEqual(client.completions.calls, 2)
        self.assertIn("role=intermediate", " ".join(logs.output))
        self.assertIn("role=leaf", " ".join(logs.output))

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
        leaf = BQLeaf(key="A", name="Area", name_path="Area")
        with patch("bq_tagging.llm_client.asyncio.sleep", new=AsyncMock()):
            result = await llm.select_leaves("text", [leaf])
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(result.attempt_logs), 2)
        self.assertIsNotNone(result.attempt_logs[0].error_message)
        self.assertEqual(result.attempt_logs[1].prompt_tokens, 10)
        self.assertEqual(len(result.value.results), 1)
        self.assertEqual(result.value.results[0].relevance_score, 0.9)

    async def test_exhausted_invalid_json_raises_typed_error(self) -> None:
        client = FakeClient(["bad"])
        settings = Settings(llm_model_intermediate="model", llm_max_retries=0)
        llm = OpenAICompatibleLLM(settings, client=client)
        leaf = BQLeaf(key="A", name="Area", name_path="Area")
        with self.assertRaises(LLMCallError) as context:
            await llm.select_leaves("text", [leaf])
        self.assertEqual(context.exception.attempts, 1)
        self.assertEqual(len(context.exception.attempt_logs), 1)
        self.assertIsNotNone(context.exception.attempt_logs[0].error_message)

    async def test_optional_reasoning_effort_is_forwarded(self) -> None:
        client = FakeClient(['{"results":[]}'])
        settings = Settings(
            llm_model_intermediate="model",
            llm_reasoning_effort="none",
            llm_max_retries=0,
        )
        llm = OpenAICompatibleLLM(settings, client=client)
        leaf = BQLeaf(key="A", name="Area", name_path="Area")
        await llm.select_leaves("text", [leaf])
        self.assertEqual(client.completions.last_kwargs["reasoning_effort"], "none")

    async def test_role_specific_extra_body_is_forwarded(self) -> None:
        client = FakeClient(
            [
                '{"results":[]}',
                '{"results":[]}',
            ]
        )
        settings = Settings(
            llm_model_intermediate="qwen",
            llm_model_leaf="glm",
            llm_intermediate_extra_body={
                "chat_template_kwargs": {"enable_thinking": False}
            },
            llm_max_retries=0,
        )
        llm = OpenAICompatibleLLM(settings, client=client)
        await llm.test_connection()
        self.assertEqual(
            client.completions.call_kwargs[0]["extra_body"],
            {"chat_template_kwargs": {"enable_thinking": False}},
        )
        self.assertNotIn("extra_body", client.completions.call_kwargs[1])

    async def test_parse_failure_reports_finish_reason_and_content(self) -> None:
        # 잘린 응답은 로그만으로 max_tokens 문제임을 알 수 있어야 한다.
        client = FakeClient(['{"results":[{"bqdomain_key":"A","relevance_sco'])
        client.completions.finish_reason = "length"
        settings = Settings(llm_model_intermediate="model", llm_max_retries=0)
        llm = OpenAICompatibleLLM(settings, client=client)
        leaf = BQLeaf(key="A", name="Area", name_path="Area")
        with self.assertRaises(LLMCallError) as context:
            await llm.select_leaves("text", [leaf])
        message = str(context.exception)
        self.assertIn("finish_reason=length", message)
        self.assertIn('{"results"', message)

    async def test_empty_response_is_reported_as_empty(self) -> None:
        client = FakeClient([""])
        settings = Settings(llm_model_intermediate="model", llm_max_retries=0)
        llm = OpenAICompatibleLLM(settings, client=client)
        leaf = BQLeaf(key="A", name="Area", name_path="Area")
        with self.assertRaises(LLMCallError) as context:
            await llm.select_leaves("text", [leaf])
        self.assertIn("content=[empty]", str(context.exception))
        self.assertIn("content_len=0", str(context.exception))

    async def test_rate_limit_exhaustion_is_marked_pending(self) -> None:
        client = SimpleNamespace(
            chat=SimpleNamespace(completions=RateLimitedCompletions())
        )
        settings = Settings(llm_model_intermediate="model", llm_max_retries=0)
        llm = OpenAICompatibleLLM(settings, client=client)
        leaf = BQLeaf(key="A", name="Area", name_path="Area")
        with self.assertRaises(LLMCallError) as context:
            await llm.select_leaves("text", [leaf])
        self.assertTrue(context.exception.pending)


if __name__ == "__main__":
    unittest.main()
