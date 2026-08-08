"""Async OpenAI-compatible client with JSON validation and retry."""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
from time import perf_counter
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

from .config import Settings
from .models import (
    BQLeaf,
    ConfirmationResponse,
    IntermediateChoice,
    IntermediateResponse,
    LLMAttempt,
    LLMEvaluation,
)
from .prompts import SYSTEM_PROMPT, confirmation_prompt, selection_prompt


LOGGER = logging.getLogger(__name__)
ModelT = TypeVar("ModelT", bound=BaseModel)
CODE_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class ResponseParseError(RuntimeError):
    """Raised when a response cannot be parsed, carrying why the response looked that way."""


class LLMCallError(RuntimeError):
    def __init__(
        self,
        message: str,
        attempts: int,
        attempt_logs: tuple[LLMAttempt, ...] = (),
        pending: bool = False,
    ):
        super().__init__(message)
        self.attempts = attempts
        self.attempt_logs = attempt_logs
        self.pending = pending


class TaggingLLM(Protocol):
    async def select_leaves(self, text: str, leaves: list[BQLeaf]) -> LLMEvaluation: ...

    async def confirm_leaves(self, text: str, leaves: list[BQLeaf]) -> LLMEvaluation: ...


def parse_json_model(content: str, model: type[ModelT]) -> ModelT:
    match = CODE_FENCE.match(content)
    if match:
        content = match.group(1)
    data = json.loads(content)
    return model.model_validate(data)


class OpenAICompatibleLLM:
    def __init__(self, settings: Settings, client: Any | None = None):
        self.settings = settings
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_llm_calls)
        if client is None:
            try:
                from openai import AsyncOpenAI
            except ImportError as exc:  # pragma: no cover - depends on runtime installation
                raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from exc
            client = AsyncOpenAI(
                base_url=settings.openai_base_url,
                api_key=settings.openai_api_key,
                timeout=settings.llm_timeout_sec,
            )
        self._client = client

    async def test_connection(self) -> None:
        """Verify both configured model roles with small, schema-validated requests."""
        checks = (
            (
                "intermediate",
                self.settings.llm_model_intermediate,
                'Connection test. Return only this JSON object: {"results":[]}',
                IntermediateResponse,
                self.settings.llm_intermediate_max_tokens,
                self.settings.llm_intermediate_extra_body,
            ),
            (
                "leaf",
                self.settings.llm_model_leaf,
                'Connection test. Return only this JSON object: {"results":[]}',
                ConfirmationResponse,
                self.settings.llm_leaf_max_tokens,
                self.settings.llm_leaf_extra_body,
            ),
        )
        for role, model, prompt, response_model, max_tokens, extra_body in checks:
            LOGGER.info("LLM connection test starting | role=%s | model=%s", role, model)
            evaluation = await self._request(
                model=model,
                user_prompt=prompt,
                response_model=response_model,
                max_tokens=max_tokens,
                extra_body=extra_body,
            )
            LOGGER.info(
                "LLM connection test succeeded | role=%s | model=%s | latency_ms=%.1f",
                role,
                model,
                evaluation.latency_ms,
            )

    async def select_leaves(self, text: str, leaves: list[BQLeaf]) -> LLMEvaluation:
        evaluation = await self._request(
            model=self.settings.llm_model_intermediate,
            user_prompt=selection_prompt(
                _truncate(text, self.settings.max_chunk_input_tokens),
                leaves,
                self.settings.max_bq_tags_per_chunk,
            ),
            response_model=IntermediateResponse,
            max_tokens=self.settings.llm_intermediate_max_tokens,
            extra_body=self.settings.llm_intermediate_extra_body,
        )
        response = evaluation.value
        assert isinstance(response, IntermediateResponse)
        allowed = {leaf.key for leaf in leaves}
        best: dict[str, IntermediateChoice] = {}
        for result in response.results:
            if result.bqdomain_key in allowed:
                previous = best.get(result.bqdomain_key)
                if previous is None or result.relevance_score > previous.relevance_score:
                    best[result.bqdomain_key] = result
        return LLMEvaluation(
            value=IntermediateResponse(results=list(best.values())),
            attempts=evaluation.attempts,
            latency_ms=evaluation.latency_ms,
            attempt_logs=evaluation.attempt_logs,
        )

    async def confirm_leaves(self, text: str, leaves: list[BQLeaf]) -> LLMEvaluation:
        evaluation = await self._request(
            model=self.settings.llm_model_leaf,
            user_prompt=confirmation_prompt(
                _truncate(text, self.settings.max_chunk_input_tokens),
                leaves,
                max_evidence=self.settings.max_evidence_per_bq,
                max_evidence_chars=self.settings.max_evidence_chars,
            ),
            response_model=ConfirmationResponse,
            max_tokens=self.settings.llm_leaf_max_tokens,
            extra_body=self.settings.llm_leaf_extra_body,
        )
        response = evaluation.value
        assert isinstance(response, ConfirmationResponse)
        allowed = {leaf.key for leaf in leaves}
        results = [item for item in response.results if item.bqdomain_key in allowed]
        return LLMEvaluation(
            value=ConfirmationResponse(results=results),
            attempts=evaluation.attempts,
            latency_ms=evaluation.latency_ms,
            attempt_logs=evaluation.attempt_logs,
        )

    async def _request(
        self,
        *,
        model: str,
        user_prompt: str,
        response_model: type[ModelT],
        max_tokens: int,
        extra_body: dict[str, Any],
    ) -> LLMEvaluation:
        last_error: Exception | None = None
        attempts = self.settings.llm_max_retries + 1
        total_latency_ms = 0.0
        attempt_logs: list[LLMAttempt] = []
        for attempt in range(1, attempts + 1):
            started = perf_counter()
            try:
                LOGGER.info(
                    "LLM call starting | model=%s | attempt=%s | timeout_sec=%s",
                    model,
                    attempt,
                    self.settings.llm_timeout_sec,
                )
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": self.settings.llm_temperature,
                    "max_tokens": max_tokens,
                }
                if self.settings.llm_json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                if self.settings.llm_reasoning_effort:
                    kwargs["reasoning_effort"] = self.settings.llm_reasoning_effort
                if extra_body:
                    kwargs["extra_body"] = extra_body
                async with self._semaphore:
                    result = await self._client.chat.completions.create(**kwargs)
                elapsed_ms = (perf_counter() - started) * 1000
                total_latency_ms += elapsed_ms
                choice = result.choices[0]
                content = choice.message.content or ""
                try:
                    parsed = parse_json_model(content, response_model)
                except Exception as exc:
                    # Without this the response is lost exactly when it is needed:
                    # the success-path response log below is never reached.
                    raise ResponseParseError(
                        f"{type(exc).__name__}: {exc}"
                        f" | finish_reason={getattr(choice, 'finish_reason', None)}"
                        f" | content_len={len(content)}"
                        f" | content={_snippet(content)}"
                    ) from exc
                usage = getattr(result, "usage", None)
                attempt_logs.append(
                    LLMAttempt(
                        model=model,
                        prompt_tokens=getattr(usage, "prompt_tokens", None),
                        completion_tokens=getattr(usage, "completion_tokens", None),
                        latency_ms=elapsed_ms,
                    )
                )
                LOGGER.info(
                    "LLM 호출 완료 | model=%s | attempt=%s | latency_ms=%.1f | tokens=%s+%s",
                    model,
                    attempt,
                    elapsed_ms,
                    getattr(usage, "prompt_tokens", None),
                    getattr(usage, "completion_tokens", None),
                    extra={
                        "llm_model": model,
                        "prompt_tokens": getattr(usage, "prompt_tokens", None),
                        "completion_tokens": getattr(usage, "completion_tokens", None),
                        "latency_ms": round(elapsed_ms, 2),
                        "retry_count": attempt - 1,
                    },
                )
                if self.settings.log_include_llm_response:
                    LOGGER.debug("LLM response", extra={"llm_response": content})
                return LLMEvaluation(
                    parsed,
                    attempts=attempt,
                    latency_ms=total_latency_ms,
                    attempt_logs=tuple(attempt_logs),
                )
            except Exception as exc:
                # The broad API exception is deliberately caught here so retry policy covers
                # transport errors from different OpenAI-compatible implementations.
                elapsed_ms = (perf_counter() - started) * 1000
                total_latency_ms += elapsed_ms
                last_error = exc
                attempt_logs.append(
                    LLMAttempt(
                        model=model,
                        latency_ms=elapsed_ms,
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )
                LOGGER.warning(
                    "LLM 호출 실패 | model=%s | attempt=%s | error=%s",
                    model,
                    attempt,
                    str(exc),
                    extra={
                        "llm_model": model,
                        "latency_ms": round(elapsed_ms, 2),
                        "retry_count": attempt - 1,
                        "error_type": type(exc).__name__,
                        "error_message": str(exc),
                    },
                )
                if attempt < attempts:
                    delay = min(8.0, 0.5 * (2 ** (attempt - 1))) + random.uniform(0.0, 0.1)
                    await asyncio.sleep(delay)
        raise LLMCallError(
            f"LLM failed after {attempts} attempts: {last_error}",
            attempts,
            tuple(attempt_logs),
            pending=_is_rate_limit_error(last_error),
        )

    async def close(self) -> None:
        close = getattr(self._client, "close", None)
        if close is not None:
            result = close()
            if hasattr(result, "__await__"):
                await result


def _snippet(content: str, limit: int = 300) -> str:
    """Short single-line view of a response for failure logs."""
    if not content:
        return "[empty]"
    flat = " ".join(content.split())
    return flat[:limit] + ("..." if len(flat) > limit else "")


def _truncate(text: str, max_tokens: int) -> str:
    # Conservative token-free approximation: four characters per token.
    return text[: max_tokens * 4]


def _is_rate_limit_error(error: Exception | None) -> bool:
    if error is None:
        return False
    status_code = getattr(error, "status_code", None)
    response = getattr(error, "response", None)
    if status_code is None and response is not None:
        status_code = getattr(response, "status_code", None)
    return status_code == 429 or type(error).__name__ == "RateLimitError"
