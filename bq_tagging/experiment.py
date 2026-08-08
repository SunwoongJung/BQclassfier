"""Run lifecycle: hierarchy, chunk iteration, classification, persistence.

Keeps max_concurrent_chunks tasks in flight rather than processing fixed groups,
so a slow chunk does not idle the other workers.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from time import perf_counter
from typing import Protocol

from .bfs_tagger import BfsTagger
from .config import Settings
from .hierarchy import Hierarchy, cache_exists, load_hierarchy, save_hierarchy
from .models import Chunk, ChunkResult, RunSettings, TaggingStatus


LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class RunSummary:
    chunk_cnt: int = 0
    tagged_cnt: int = 0
    untagged_cnt: int = 0
    failed_cnt: int = 0
    pending_cnt: int = 0
    saved_cnt: int = 0
    save_failed_cnt: int = 0
    total_llm_call_cnt: int = 0
    total_seconds: float = 0.0
    err_msg: str | None = None


class RunRepository(Protocol):
    def load_hierarchy(self) -> Hierarchy: ...
    def iter_chunks(
        self, *, limit: int | None = None, chunk_id: str | None = None
    ) -> Iterable[Chunk]: ...
    def start_run(
        self, run_id: str, run: RunSettings, hierarchy: Hierarchy, chunk_count: int
    ) -> None: ...
    def finish_run(self, run_id: str, summary: dict, status: str = "DONE") -> None: ...
    def save_chunk_result(self, run_id: str, result: ChunkResult) -> None: ...


def resolve_hierarchy(
    repository: RunRepository, settings: Settings, *, regenerate: bool = False
) -> Hierarchy:
    """Use the cached hierarchy unless a rebuild was explicitly requested.

    Regenerating hits Oracle, so it stays opt-in: the taxonomy changes far less
    often than experiments are run.
    """
    path = settings.hierarchy_cache_path
    if not regenerate and cache_exists(path):
        LOGGER.info("계층 캐시 사용 | path=%s", path)
        return load_hierarchy(path)
    LOGGER.info("계층 재생성 시작 | path=%s", path)
    hierarchy = repository.load_hierarchy()
    save_hierarchy(hierarchy, path)
    LOGGER.info(
        "계층 재생성 완료 | nodes=%s | max_level=%s",
        len(hierarchy.nodes),
        hierarchy.max_level,
    )
    return hierarchy


class ExperimentRunner:
    def __init__(self, repository: RunRepository, llm, settings: Settings):
        self.repository = repository
        self.llm = llm
        self.settings = settings

    async def run(
        self,
        run: RunSettings,
        *,
        regenerate_hierarchy: bool = False,
        limit: int | None = None,
        chunk_id: str | None = None,
        run_id: str | None = None,
        progress=None,
    ) -> tuple[str, RunSummary]:
        run.validate()
        run_id = run_id or uuid.uuid4().hex[:16]
        started = perf_counter()
        summary = RunSummary()

        hierarchy = await asyncio.to_thread(
            resolve_hierarchy, self.repository, self.settings, regenerate=regenerate_hierarchy
        )
        tagger = BfsTagger(hierarchy, self.llm, self.settings, run)
        await asyncio.to_thread(
            self.repository.start_run, run_id, run, hierarchy, limit or 0
        )
        LOGGER.info(
            "실험 시작 | run=%s | direction=%s | threshold=%s | top_n=%s | nodes=%s",
            run_id,
            run.direction,
            run.score_threshold,
            run.top_n,
            len(hierarchy.nodes),
        )
        try:
            chunks = self.repository.iter_chunks(limit=limit, chunk_id=chunk_id)
            await self._process(tagger, run_id, chunks, summary, progress)
            status = "DONE"
        except Exception as exc:
            summary.err_msg = f"{type(exc).__name__}: {exc}"
            status = "FAILED"
            LOGGER.exception("실험 실패 | run=%s", run_id)
        summary.total_seconds = perf_counter() - started
        await asyncio.to_thread(
            self.repository.finish_run, run_id, asdict(summary), status
        )
        LOGGER.info("실험 종료 | run=%s | status=%s | %s", run_id, status, asdict(summary))
        return run_id, summary

    async def _process(self, tagger, run_id, chunks, summary, progress) -> None:
        iterator = iter(chunks)
        in_flight: set[asyncio.Task[ChunkResult]] = set()
        exhausted = False
        while True:
            while not exhausted and len(in_flight) < self.settings.max_concurrent_chunks:
                chunk = next(iterator, None)
                if chunk is None:
                    exhausted = True
                    break
                summary.chunk_cnt += 1
                in_flight.add(asyncio.create_task(tagger.tag(chunk)))
            if not in_flight:
                return
            done, in_flight = await asyncio.wait(
                in_flight, return_when=asyncio.FIRST_COMPLETED
            )
            for task in done:
                await self._record(run_id, task.result(), summary)
                if progress is not None:
                    progress(summary)

    async def _record(self, run_id: str, result: ChunkResult, summary: RunSummary) -> None:
        if result.status == TaggingStatus.TAGGED:
            summary.tagged_cnt += 1
        elif result.status == TaggingStatus.UNTAGGED:
            summary.untagged_cnt += 1
        elif result.status == TaggingStatus.PENDING:
            summary.pending_cnt += 1
        else:
            summary.failed_cnt += 1
        summary.total_llm_call_cnt += result.llm_call_count
        try:
            await asyncio.to_thread(self.repository.save_chunk_result, run_id, result)
            summary.saved_cnt += 1
        except Exception as exc:
            summary.save_failed_cnt += 1
            LOGGER.exception(
                "결과 저장 실패 | run=%s | chunk=%s | error=%s",
                run_id,
                result.chunk_id,
                exc,
            )
