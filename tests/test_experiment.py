from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from bq_tagging.config import Settings
from bq_tagging.experiment import ExperimentRunner, resolve_hierarchy
from bq_tagging.hierarchy import build_hierarchy, save_hierarchy
from bq_tagging.models import (
    BACKWARD,
    Chunk,
    LevelChoice,
    LevelResponse,
    LLMAttempt,
    LLMEvaluation,
    RunSettings,
)


ROWS = [
    ("C", None, "제품"),
    ("C07", "C", "memory solution"),
    ("C0701", "C07", "DRAM"),
    ("B", None, "회사"),
    ("B01", "B", "고객"),
]
TEMPLATE = "$candidates $chunk $top_n"


class FakeLLM:
    async def judge_level(self, text, nodes, *, template, top_n, level, direction):
        ranked = sorted(nodes, key=lambda n: n.key)[:top_n]
        return LLMEvaluation(
            LevelResponse(
                results=[
                    LevelChoice(bqdomain_key=n.key, relevance_score=0.9, rationale="이유")
                    for n in ranked
                ]
            ),
            attempt_logs=(LLMAttempt(model="m", prompt_tokens=10, completion_tokens=5, latency_ms=1.0),),
        )


class FakeRepository:
    def __init__(self, chunks, hierarchy_rows=ROWS):
        self.chunks = chunks
        self.hierarchy_rows = hierarchy_rows
        self.hierarchy_loads = 0
        self.runs: list[tuple] = []
        self.finished: list[tuple] = []
        self.saved: list = []

    def load_hierarchy(self):
        self.hierarchy_loads += 1
        return build_hierarchy(self.hierarchy_rows, source_table="PRTL_BQDOMAIN")

    def iter_chunks(self, *, limit=None, chunk_id=None):
        for chunk in self.chunks:
            if chunk_id and chunk.chunk_id != chunk_id:
                continue
            yield chunk

    def start_run(self, run_id, run, hierarchy, chunk_count):
        self.runs.append((run_id, run, hierarchy, chunk_count))

    def finish_run(self, run_id, summary, status="DONE"):
        self.finished.append((run_id, summary, status))

    def save_chunk_result(self, run_id, result):
        self.saved.append((run_id, result))


def settings_for(directory: str) -> Settings:
    return Settings(
        min_chunk_text_length=1,
        max_concurrent_chunks=3,
        hierarchy_cache_path=str(Path(directory) / "hierarchy.json"),
    )


class HierarchyCacheTests(unittest.TestCase):
    def test_cache_is_used_without_touching_the_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = settings_for(directory)
            save_hierarchy(build_hierarchy(ROWS), config.hierarchy_cache_path)
            repository = FakeRepository([])
            resolve_hierarchy(repository, config)
        self.assertEqual(repository.hierarchy_loads, 0)

    def test_missing_cache_triggers_a_build(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = settings_for(directory)
            repository = FakeRepository([])
            hierarchy = resolve_hierarchy(repository, config)
            self.assertTrue(Path(config.hierarchy_cache_path).exists())
        self.assertEqual(repository.hierarchy_loads, 1)
        self.assertEqual(hierarchy.source_table, "PRTL_BQDOMAIN")

    def test_regenerate_rebuilds_even_when_cached(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = settings_for(directory)
            save_hierarchy(build_hierarchy(ROWS), config.hierarchy_cache_path)
            repository = FakeRepository([])
            resolve_hierarchy(repository, config, regenerate=True)
        self.assertEqual(repository.hierarchy_loads, 1)


class RunTests(unittest.IsolatedAsyncioTestCase):
    async def test_run_saves_every_chunk_and_summarises(self) -> None:
        chunks = [Chunk(f"K{i}", "충분히 긴 원문") for i in range(5)]
        with tempfile.TemporaryDirectory() as directory:
            config = settings_for(directory)
            repository = FakeRepository(chunks)
            runner = ExperimentRunner(repository, FakeLLM(), config)
            run_id, summary = await runner.run(
                RunSettings(direction=BACKWARD, prompt_text=TEMPLATE, llm_model="m")
            )

        self.assertEqual(summary.chunk_cnt, 5)
        self.assertEqual(summary.tagged_cnt, 5)
        self.assertEqual(summary.saved_cnt, 5)
        self.assertEqual(len(repository.saved), 5)
        # 실행은 시작과 종료가 각각 한 번씩 기록된다.
        self.assertEqual(len(repository.runs), 1)
        self.assertEqual(repository.finished[0][2], "DONE")
        self.assertEqual(repository.runs[0][0], run_id)

    async def test_settings_are_snapshotted_onto_the_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = FakeRepository([Chunk("K1", "충분히 긴 원문")])
            runner = ExperimentRunner(repository, FakeLLM(), settings_for(directory))
            await runner.run(
                RunSettings(
                    direction=BACKWARD,
                    score_threshold=0.7,
                    top_n=3,
                    prompt_text=TEMPLATE,
                    llm_model="m",
                )
            )
        _, run, hierarchy, _ = repository.runs[0]
        self.assertEqual(run.score_threshold, 0.7)
        self.assertEqual(run.top_n, 3)
        self.assertEqual(run.prompt_text, TEMPLATE)
        self.assertEqual(len(hierarchy.nodes), 5)

    async def test_save_failure_does_not_stop_the_run(self) -> None:
        class Failing(FakeRepository):
            def save_chunk_result(self, run_id, result):
                raise RuntimeError("ORA-00001")

        with tempfile.TemporaryDirectory() as directory:
            repository = Failing([Chunk("K1", "원문"), Chunk("K2", "원문")])
            runner = ExperimentRunner(repository, FakeLLM(), settings_for(directory))
            _, summary = await runner.run(
                RunSettings(direction=BACKWARD, prompt_text=TEMPLATE, llm_model="m")
            )
        self.assertEqual(summary.chunk_cnt, 2)
        self.assertEqual(summary.save_failed_cnt, 2)
        self.assertEqual(repository.finished[0][2], "DONE")

    async def test_summary_is_json_serialisable_for_the_progress_api(self) -> None:
        # RunSummary 는 slots 데이터클래스라 __dict__ 가 없다. 콘솔이 진행률을
        # 내보내려면 asdict 로 변환돼야 하고, 그 결과는 JSON 이 돼야 한다.
        seen: list[dict] = []

        with tempfile.TemporaryDirectory() as directory:
            repository = FakeRepository([Chunk("K1", "원문"), Chunk("K2", "원문")])
            runner = ExperimentRunner(repository, FakeLLM(), settings_for(directory))
            _, summary = await runner.run(
                RunSettings(direction=BACKWARD, prompt_text=TEMPLATE, llm_model="m"),
                progress=lambda s: seen.append(asdict(s)),
            )

        self.assertEqual(len(seen), 2)
        json.dumps(seen[-1])
        json.dumps(asdict(summary))
        self.assertEqual(seen[-1]["chunk_cnt"], 2)
        # slots 이라 vars() 는 실패한다. 이게 콘솔이 asdict 를 써야 하는 이유다.
        with self.assertRaises(TypeError):
            vars(summary)

    async def test_bad_direction_is_rejected_before_any_work(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            repository = FakeRepository([Chunk("K1", "원문")])
            runner = ExperimentRunner(repository, FakeLLM(), settings_for(directory))
            with self.assertRaisesRegex(ValueError, "direction"):
                await runner.run(RunSettings(direction="UP", prompt_text=TEMPLATE))
        self.assertEqual(repository.runs, [])


if __name__ == "__main__":
    unittest.main()
