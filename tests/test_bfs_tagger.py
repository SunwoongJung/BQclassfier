from __future__ import annotations

import unittest

from bq_tagging.bfs_tagger import BfsTagger
from bq_tagging.config import Settings
from bq_tagging.hierarchy import build_hierarchy
from bq_tagging.llm_client import LLMCallError
from bq_tagging.models import (
    BACKWARD,
    Chunk,
    FORWARD,
    LevelChoice,
    LevelResponse,
    LLMAttempt,
    LLMEvaluation,
    RunSettings,
)


TEMPLATE = "candidates=$candidates chunk=$chunk top=$top_n level=$level dir=$direction"


def sample_rows():
    # 제품 가지는 3단계, 회사 가지는 2단계에서 끝난다.
    return [
        ("C", None, "제품"),
        ("C07", "C", "memory solution"),
        ("C0701", "C07", "DRAM"),
        ("C0702", "C07", "NAND"),
        ("B", None, "회사"),
        ("B01", "B", "고객"),
    ]


class FakeLLM:
    """레벨마다 키→점수를 미리 정해두고 그대로 돌려준다."""

    def __init__(self, scores: dict[str, float]):
        self.scores = scores
        self.calls: list[tuple[int, list[str]]] = []

    async def judge_level(self, text, nodes, *, template, top_n, level, direction):
        self.calls.append((level, [node.key for node in nodes]))
        ranked = sorted(
            ((node.key, self.scores.get(node.key, 0.0)) for node in nodes),
            key=lambda item: item[1],
            reverse=True,
        )[:top_n]
        return LLMEvaluation(
            LevelResponse(
                results=[
                    LevelChoice(bqdomain_key=key, relevance_score=score, rationale="이유")
                    for key, score in ranked
                ]
            ),
            attempt_logs=(LLMAttempt(model="m", latency_ms=1.0),),
        )


def tagger(llm, direction, **overrides):
    run = RunSettings(direction=direction, prompt_text=TEMPLATE, **overrides)
    return BfsTagger(
        build_hierarchy(sample_rows()), llm, Settings(min_chunk_text_length=1), run
    )


class ForwardTests(unittest.IsolatedAsyncioTestCase):
    async def test_walks_down_through_surviving_children(self) -> None:
        llm = FakeLLM({"C": 0.9, "B": 0.2, "C07": 0.8, "C0701": 0.85, "C0702": 0.1})
        result = await tagger(llm, FORWARD).tag(Chunk("K1", "메모리 관련 원문"))

        self.assertEqual(result.status, "TAGGED")
        self.assertEqual([step.level for step in result.steps], [1, 2, 3])
        # 레벨 1 은 전체, 이후는 생존자의 자식만 후보가 된다.
        self.assertEqual(llm.calls[0][1], ["B", "C"])
        self.assertEqual(llm.calls[1][1], ["C07"])
        self.assertEqual(llm.calls[2][1], ["C0701", "C0702"])
        # 최종은 가장 깊은 생존 레벨에서 나온다.
        self.assertEqual(result.final_keys, ["C0701"])

    async def test_stops_when_a_level_has_no_survivor(self) -> None:
        llm = FakeLLM({"C": 0.1, "B": 0.1})
        result = await tagger(llm, FORWARD).tag(Chunk("K1", "관련 없는 원문"))
        self.assertEqual(result.status, "UNTAGGED")
        self.assertEqual(len(result.steps), 1)
        self.assertEqual(result.final_keys, [])


class BackwardTests(unittest.IsolatedAsyncioTestCase):
    async def test_walks_up_through_surviving_parents(self) -> None:
        llm = FakeLLM({"C0701": 0.9, "C0702": 0.2, "C07": 0.8, "C": 0.75, "B01": 0.1, "B": 0.1})
        result = await tagger(llm, BACKWARD).tag(Chunk("K1", "메모리 관련 원문"))

        self.assertEqual([step.level for step in result.steps], [3, 2, 1])
        # 최하위 레벨 전체로 시작한다.
        self.assertEqual(llm.calls[0][1], ["C0701", "C0702"])
        # 다음은 생존자의 부모만, 단 그 레벨에서 끝나는 B01 이 합류한다.
        self.assertEqual(llm.calls[1][1], ["B01", "C07"])
        self.assertEqual(llm.calls[2][1], ["C"])
        self.assertEqual(result.final_keys, ["C0701"])

    async def test_shallow_terminal_can_win(self) -> None:
        # 레벨 3 후보는 전부 탈락하고, 레벨 2 에서 합류한 B01 만 살아남는다.
        llm = FakeLLM({"C0701": 0.1, "C0702": 0.1, "B01": 0.9, "C07": 0.1, "B": 0.8})
        result = await tagger(llm, BACKWARD).tag(Chunk("K1", "고객 관련 원문"))
        self.assertEqual(result.final_keys, ["B01"])
        self.assertEqual(result.status, "TAGGED")

    async def test_node_is_dropped_when_an_ancestor_fails(self) -> None:
        # C0701 은 최하위에서 살아남지만 부모 C07 이 탈락하므로 최종에서 빠진다.
        # 대신 조상 체인이 온전한 B01 이 결과가 된다.
        llm = FakeLLM(
            {"C0701": 0.95, "C0702": 0.1, "C07": 0.1, "B01": 0.7, "C": 0.9, "B": 0.9}
        )
        result = await tagger(llm, BACKWARD).tag(Chunk("K1", "원문"))
        self.assertEqual(result.steps[0].survived_keys, ["C0701"])
        self.assertEqual(result.final_keys, ["B01"])

    async def test_threshold_and_top_n_are_applied(self) -> None:
        llm = FakeLLM({"C0701": 0.9, "C0702": 0.55, "C07": 0.9, "C": 0.9, "B01": 0.6, "B": 0.9})
        result = await tagger(llm, BACKWARD, score_threshold=0.8, top_n=1).tag(
            Chunk("K1", "원문")
        )
        first = result.steps[0]
        # top_n 만큼만 반환되고, 임계값을 넘은 것만 생존한다.
        self.assertEqual(len(first.returned), 1)
        self.assertEqual(first.survived_keys, ["C0701"])


class ResultShapeTests(unittest.IsolatedAsyncioTestCase):
    async def test_steps_record_candidate_counts_and_rationale(self) -> None:
        llm = FakeLLM({"C": 0.9, "B": 0.2, "C07": 0.8, "C0701": 0.85, "C0702": 0.1})
        result = await tagger(llm, FORWARD).tag(Chunk("K1", "원문"))
        first = result.steps[0]
        self.assertEqual(first.candidate_count, 2)
        self.assertEqual(first.step_no, 1)
        self.assertEqual(first.returned[0].rationale, "이유")
        self.assertEqual(first.returned[0].rank_no, 1)
        self.assertEqual(result.llm_call_count, 3)
        # 최종에 포함된 후보만 is_final 이다.
        final_flags = {
            node.bqdomain_key: node.is_final
            for step in result.steps
            for node in step.returned
        }
        self.assertTrue(final_flags["C0701"])
        self.assertFalse(final_flags["C07"])

    async def test_short_text_skips_the_llm(self) -> None:
        llm = FakeLLM({})
        run = RunSettings(direction=FORWARD, prompt_text=TEMPLATE)
        result = await BfsTagger(
            build_hierarchy(sample_rows()), llm, Settings(min_chunk_text_length=10), run
        ).tag(Chunk("K1", "짧음"))
        self.assertEqual(result.status, "UNTAGGED")
        self.assertEqual(llm.calls, [])

    async def test_rate_limited_run_is_pending(self) -> None:
        class RateLimited(FakeLLM):
            async def judge_level(self, *args, **kwargs):
                raise LLMCallError("rate limited", attempts=3, pending=True)

        result = await tagger(RateLimited({}), FORWARD).tag(Chunk("K1", "원문"))
        self.assertEqual(result.status, "PENDING")

    async def test_invalid_direction_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "direction"):
            tagger(FakeLLM({}), "SIDEWAYS")


if __name__ == "__main__":
    unittest.main()
