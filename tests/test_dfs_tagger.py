from __future__ import annotations

import unittest

from bq_tagging.bq_tree import build_bq_tree
from bq_tagging.config import Settings
from bq_tagging.dfs_tagger import DfsTagger
from bq_tagging.llm_client import LLMCallError
from bq_tagging.models import (
    BQDomain,
    Chunk,
    IntermediateChoice,
    IntermediateResponse,
    KeywordSelection,
    LLMAttempt,
    LLMEvaluation,
    LeafResponse,
    TargetKeyword,
)


class FakeLLM:
    def __init__(self, selections: dict[tuple[str, ...], dict[str, float]], leaves: dict[str, LeafResponse]):
        self.selections = selections
        self.leaves = leaves
        self.candidate_calls: list[tuple[str, ...]] = []

    async def select_children(self, text, candidates):
        keys = tuple(node.key for node in candidates)
        self.candidate_calls.append(keys)
        results = [
            IntermediateChoice(bqdomain_key=key, relevance_score=score)
            for key, score in self.selections.get(keys, {}).items()
        ]
        return LLMEvaluation(
            IntermediateResponse(results=results),
            attempt_logs=(LLMAttempt(model="intermediate", latency_ms=1.0),),
        )

    async def evaluate_leaf(self, text, node):
        return LLMEvaluation(
            self.leaves[node.key],
            attempt_logs=(LLMAttempt(model="leaf", latency_ms=1.0),),
        )


def make_tree():
    return build_bq_tree(
        [
            BQDomain("R", None, "Root"),
            BQDomain("A", "R", "Area A"),
            BQDomain("A1", "A", "Leaf A1", (TargetKeyword(1, "Allowed"),)),
            BQDomain("B", "R", "Leaf B", (TargetKeyword(2, "Beta"),)),
        ]
    )


class DfsTaggerTests(unittest.IsolatedAsyncioTestCase):
    async def test_recurses_into_children_and_tags_multiple_branches(self) -> None:
        llm = FakeLLM(
            {
                ("R",): {"R": 0.9},
                ("A", "B"): {"A": 0.8, "B": 0.7},
                ("A1",): {"A1": 0.95},
            },
            {
                "A1": LeafResponse(
                    relevance_score=0.95,
                    target_keywords=[
                        KeywordSelection(seqno=1, name="Allowed"),
                        KeywordSelection(seqno=999, name="Invented"),
                    ],
                ),
                "B": LeafResponse(relevance_score=0.75, target_keywords=[]),
            },
        )
        settings = Settings(min_chunk_text_length=1, max_bq_tags_per_chunk=5)
        with self.assertLogs("bq_tagging.dfs_tagger", level="INFO") as captured:
            response = await DfsTagger(make_tree(), llm, settings).tag(
                Chunk("C1", "useful text")
            )

        self.assertEqual(response.tagging_status, "TAGGED")
        self.assertEqual(response.bqdomain_keys, ["A1", "B"])
        self.assertEqual(response.lv1_bqdomain_keys, ["R"])
        self.assertEqual(response.target_keywords, ["Allowed"])
        self.assertEqual(response.bq_tag_details[0].bqdomain_nm, "Leaf A1")
        self.assertEqual(response.bq_tag_details[0].leaf_entity_nm, "Leaf A1")
        self.assertIn(("A1",), llm.candidate_calls)
        self.assertNotIn(("A",), llm.candidate_calls)
        self.assertEqual(response.llm_call_count, 5)
        self.assertEqual(len(response.llm_call_logs), 5)
        self.assertEqual(response.llm_call_logs[-1].node_type, "LEAF")
        final_path_logs = [
            line for line in captured.output if "최종 선택 경로" in line
        ]
        self.assertEqual(len(final_path_logs), 1)
        self.assertIn("paths=R > A > A1 || R > B", final_path_logs[0])

    async def test_prunes_intermediate_score_and_limits_top_n(self) -> None:
        llm = FakeLLM(
            {
                ("R",): {"R": 1.0},
                ("A", "B"): {"A": 0.4, "B": 0.8},
            },
            {"B": LeafResponse(relevance_score=0.9, target_keywords=[])},
        )
        settings = Settings(
            min_chunk_text_length=1,
            intermediate_threshold=0.5,
            max_bq_tags_per_chunk=1,
        )
        response = await DfsTagger(make_tree(), llm, settings).tag(Chunk("C1", "text"))
        self.assertEqual(response.bqdomain_keys, ["B"])
        self.assertNotIn(("A1",), llm.candidate_calls)

    async def test_top_n_keeps_highest_leaf_score(self) -> None:
        llm = FakeLLM(
            {
                ("R",): {"R": 1.0},
                ("A", "B"): {"A": 0.8, "B": 0.8},
                ("A1",): {"A1": 0.8},
            },
            {
                "A1": LeafResponse(relevance_score=0.95, target_keywords=[]),
                "B": LeafResponse(relevance_score=0.75, target_keywords=[]),
            },
        )
        response = await DfsTagger(
            make_tree(), llm, Settings(min_chunk_text_length=1, max_bq_tags_per_chunk=1)
        ).tag(Chunk("C1", "text"))
        self.assertEqual(response.bqdomain_keys, ["A1"])

    async def test_each_tag_keeps_its_own_lv1_context(self) -> None:
        tree = build_bq_tree(
            [
                BQDomain("R1", None, "Root One"),
                BQDomain("L1", "R1", "Leaf One"),
                BQDomain("R2", None, "Root Two"),
                BQDomain("L2", "R2", "Leaf Two"),
            ]
        )
        llm = FakeLLM(
            {
                ("R1", "R2"): {"R1": 1.0, "R2": 1.0},
                ("L1",): {"L1": 1.0},
                ("L2",): {"L2": 1.0},
            },
            {
                "L1": LeafResponse(relevance_score=0.9, target_keywords=[]),
                "L2": LeafResponse(relevance_score=0.8, target_keywords=[]),
            },
        )
        response = await DfsTagger(tree, llm, Settings(min_chunk_text_length=1)).tag(
            Chunk("C1", "text")
        )
        pairs = {
            detail.bqdomain_key: (detail.lv1_bqdomain_key, detail.lv1_bqdomain_nm)
            for detail in response.bq_tag_details
        }
        self.assertEqual(pairs, {"L1": ("R1", "Root One"), "L2": ("R2", "Root Two")})

    async def test_short_text_is_untagged_without_llm(self) -> None:
        llm = FakeLLM({}, {})
        with self.assertLogs("bq_tagging.dfs_tagger", level="INFO") as captured:
            response = await DfsTagger(
                make_tree(), llm, Settings(min_chunk_text_length=10)
            ).tag(Chunk("C1", "short"))
        self.assertEqual(response.tagging_status, "UNTAGGED")
        self.assertEqual(response.llm_call_count, 0)
        self.assertTrue(
            any("최종 선택 경로 | chunk=C1 | paths=NONE" in line for line in captured.output)
        )

    async def test_exhausted_llm_error_becomes_failed(self) -> None:
        class BrokenLLM(FakeLLM):
            async def select_children(self, text, candidates):
                raise LLMCallError("bad JSON", attempts=3)

        response = await DfsTagger(
            make_tree(), BrokenLLM({}, {}), Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "valid text"))
        self.assertEqual(response.tagging_status, "FAILED")
        self.assertEqual(response.llm_call_count, 3)
        self.assertIn("bad JSON", response.error or "")

    async def test_exhausted_rate_limit_remains_pending(self) -> None:
        class RateLimitedLLM(FakeLLM):
            async def select_children(self, text, candidates):
                raise LLMCallError("rate limited", attempts=3, pending=True)

        response = await DfsTagger(
            make_tree(), RateLimitedLLM({}, {}), Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "valid text"))
        self.assertEqual(response.tagging_status, "PENDING")
        self.assertEqual(response.llm_call_count, 3)


if __name__ == "__main__":
    unittest.main()
