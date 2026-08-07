from __future__ import annotations

import asyncio
import unittest

from bq_tagging.batch_runner import BatchRunner
from bq_tagging.config import Settings
from bq_tagging.models import Chunk, TagResponse, TaggingStatus


class FakeTagger:
    def __init__(self, delays: dict[str, float]):
        self.delays = delays
        self.events: list[tuple[str, str]] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def tag(self, chunk: Chunk) -> TagResponse:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        self.events.append(("start", chunk.chunk_id))
        await asyncio.sleep(self.delays[chunk.chunk_id])
        self.in_flight -= 1
        self.events.append(("end", chunk.chunk_id))
        return TagResponse(
            chunk_id=chunk.chunk_id,
            tagging_status=TaggingStatus.TAGGED,
            llm_call_count=1,
        )


class FakeRepository:
    def __init__(self) -> None:
        self.saved: list[str] = []
        self.batch_summary: dict | None = None

    def save_tag_response(self, response: TagResponse, batch_id: str = "") -> None:
        self.saved.append(response.chunk_id)

    def save_batch_log(self, batch_id, started_at, finished_at, summary) -> None:
        self.batch_summary = summary


class BatchRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_chunk_does_not_block_the_next_ones(self) -> None:
        # A fixed-wave runner would hold C2 until the slow C0 finished.
        tagger = FakeTagger({"C0": 0.20, "C1": 0.01, "C2": 0.01, "C3": 0.01})
        repository = FakeRepository()
        settings = Settings(max_concurrent_chunks=2, progress_interval=1000)

        summary = await BatchRunner(tagger, repository, settings).run(
            (Chunk(chunk_id, "text") for chunk_id in ("C0", "C1", "C2", "C3")),
            batch_id="B1",
        )

        self.assertLess(
            tagger.events.index(("start", "C2")),
            tagger.events.index(("end", "C0")),
        )
        self.assertEqual(summary.tagged, 4)
        self.assertEqual(summary.milvus_read, 4)
        self.assertEqual(sorted(repository.saved), ["C0", "C1", "C2", "C3"])

    async def test_concurrency_limit_is_respected(self) -> None:
        tagger = FakeTagger({f"C{index}": 0.01 for index in range(10)})
        settings = Settings(max_concurrent_chunks=3, progress_interval=1000)

        await BatchRunner(tagger, FakeRepository(), settings).run(
            (Chunk(f"C{index}", "text") for index in range(10)), batch_id="B1"
        )

        self.assertEqual(tagger.max_in_flight, 3)

    async def test_empty_input_completes_without_work(self) -> None:
        tagger = FakeTagger({})
        repository = FakeRepository()

        summary = await BatchRunner(
            tagger, repository, Settings(max_concurrent_chunks=4)
        ).run(iter(()), batch_id="B1")

        self.assertEqual(summary.milvus_read, 0)
        self.assertEqual(tagger.events, [])
        self.assertIsNotNone(repository.batch_summary)


if __name__ == "__main__":
    unittest.main()
