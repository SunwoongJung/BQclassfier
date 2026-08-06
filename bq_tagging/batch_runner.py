"""Bounded chunk concurrency, persistence, progress, and batch summary."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from time import perf_counter
from typing import Protocol

from .config import Settings
from .dfs_tagger import DfsTagger
from .models import Chunk, TagResponse, TaggingStatus


LOGGER = logging.getLogger(__name__)


class TagRepository(Protocol):
    def save_tag_response(self, response: TagResponse, batch_id: str = "") -> None: ...

    def save_batch_log(
        self, batch_id: str, started_at: datetime, finished_at: datetime, summary: dict
    ) -> None: ...


@dataclass(slots=True)
class BatchSummary:
    milvus_read: int = 0
    pending: int = 0
    tagged: int = 0
    untagged: int = 0
    failed: int = 0
    oracle_saved: int = 0
    oracle_failed: int = 0
    total_llm_calls: int = 0
    total_retries: int = 0
    total_llm_latency_ms: float = 0.0
    total_processing_seconds: float = 0.0
    average_llm_calls: float = 0.0
    average_processing_seconds: float = 0.0
    average_llm_latency_ms: float = 0.0


class BatchRunner:
    def __init__(self, tagger: DfsTagger, repository: TagRepository, settings: Settings):
        self.tagger = tagger
        self.repository = repository
        self.settings = settings

    async def run(self, chunks: Iterable[Chunk], batch_id: str) -> BatchSummary:
        started_at = datetime.now(timezone.utc)
        started = perf_counter()
        summary = BatchSummary()
        pending: list[Chunk] = []
        for chunk in chunks:
            summary.milvus_read += 1
            pending.append(chunk)
            if len(pending) >= self.settings.max_concurrent_chunks:
                await self._process_group(pending, summary, batch_id)
                pending = []
        if pending:
            await self._process_group(pending, summary, batch_id)

        summary.total_processing_seconds = perf_counter() - started
        if summary.milvus_read:
            summary.average_llm_calls = summary.total_llm_calls / summary.milvus_read
            summary.average_processing_seconds = (
                summary.total_processing_seconds / summary.milvus_read
            )
        if summary.total_llm_calls:
            summary.average_llm_latency_ms = (
                summary.total_llm_latency_ms / summary.total_llm_calls
            )
        finished_at = datetime.now(timezone.utc)
        result = asdict(summary)
        LOGGER.info("Batch completed", extra={"batch_id": batch_id, **result})
        try:
            await asyncio.to_thread(
                self.repository.save_batch_log, batch_id, started_at, finished_at, result
            )
        except Exception as exc:
            LOGGER.exception(
                "Failed to save batch log",
                extra={
                    "batch_id": batch_id,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                },
            )
        return summary

    async def _process_group(
        self, chunks: list[Chunk], summary: BatchSummary, batch_id: str
    ) -> None:
        results = await asyncio.gather(*(self._process(chunk, batch_id) for chunk in chunks))
        for response, oracle_saved in results:
            if response.tagging_status == TaggingStatus.TAGGED:
                summary.tagged += 1
            elif response.tagging_status == TaggingStatus.UNTAGGED:
                summary.untagged += 1
            elif response.tagging_status == TaggingStatus.PENDING:
                summary.pending += 1
            else:
                summary.failed += 1
            summary.oracle_saved += int(oracle_saved)
            summary.oracle_failed += int(not oracle_saved)
            summary.total_llm_calls += response.llm_call_count
            summary.total_retries += response.retry_count
            summary.total_llm_latency_ms += response.llm_latency_ms
        if summary.milvus_read % self.settings.progress_interval == 0:
            LOGGER.info(
                "Batch progress",
                extra={
                    "batch_id": batch_id,
                    "milvus_read": summary.milvus_read,
                    "pending": summary.pending,
                    "tagged": summary.tagged,
                    "untagged": summary.untagged,
                    "failed": summary.failed,
                },
            )

    async def _process(self, chunk: Chunk, batch_id: str) -> tuple[TagResponse, bool]:
        response = await self.tagger.tag(chunk)
        try:
            await asyncio.to_thread(
                self.repository.save_tag_response, response, batch_id=batch_id
            )
            saved = True
        except Exception as exc:
            saved = False
            LOGGER.exception(
                "Oracle chunk save failed",
                extra={
                    "batch_id": batch_id,
                    "chunk_id": chunk.chunk_id,
                    "tagging_status": response.tagging_status,
                    "oracle_saved": False,
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                },
            )
        LOGGER.info(
            "Chunk processed",
            extra={
                "batch_id": batch_id,
                "chunk_id": chunk.chunk_id,
                "tagging_status": response.tagging_status,
                "oracle_saved": saved,
                "llm_call_count": response.llm_call_count,
            },
        )
        return response, saved
