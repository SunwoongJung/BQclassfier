from __future__ import annotations

import unittest

from bq_tagging.config import Settings
from bq_tagging.flat_tagger import FlatTagger
from bq_tagging.llm_client import LLMCallError
from bq_tagging.models import (
    BQLeaf,
    Chunk,
    ConfirmationResponse,
    ConfirmedTag,
    IntermediateChoice,
    IntermediateResponse,
    KeywordSelection,
    LLMAttempt,
    LLMEvaluation,
    TargetKeyword,
)


class FakeLLM:
    def __init__(self, selection: dict[str, float], confirmations: list[ConfirmedTag]):
        self.selection = selection
        self.confirmations = confirmations
        self.selection_calls: list[list[str]] = []
        self.confirm_calls: list[list[str]] = []

    async def select_leaves(self, text, leaves):
        self.selection_calls.append([leaf.key for leaf in leaves])
        return LLMEvaluation(
            IntermediateResponse(
                results=[
                    IntermediateChoice(bqdomain_key=key, relevance_score=score)
                    for key, score in self.selection.items()
                ]
            ),
            attempt_logs=(LLMAttempt(model="select", latency_ms=1.0),),
        )

    async def confirm_leaves(self, text, leaves):
        self.confirm_calls.append([leaf.key for leaf in leaves])
        allowed = {leaf.key for leaf in leaves}
        return LLMEvaluation(
            ConfirmationResponse(
                results=[
                    item for item in self.confirmations if item.bqdomain_key in allowed
                ]
            ),
            attempt_logs=(LLMAttempt(model="confirm", latency_ms=1.0),),
        )


def make_leaves():
    return [
        BQLeaf(
            key="C07",
            name="memory solution",
            leaf_entity_nm="memory solution",
            lv1_key="C",
            lv1_name="제품",
            name_path="제품 > memory solution",
            keywords=(TargetKeyword(1, "Allowed"),),
        ),
        BQLeaf(
            key="B01",
            name="고객",
            leaf_entity_nm="고객",
            lv1_key="B",
            lv1_name="회사",
            name_path="회사 > 고객",
        ),
        BQLeaf(key="D01", name="기타", lv1_key="D", lv1_name="기타", name_path="기타"),
    ]


class FlatTaggerTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_calls_tag_the_confirmed_shortlist(self) -> None:
        llm = FakeLLM(
            {"C07": 0.9, "B01": 0.7, "D01": 0.2},
            [
                ConfirmedTag(
                    bqdomain_key="C07",
                    relevance_score=0.95,
                    evidence=["메모리 가격이 올랐다"],
                    rationale="메모리 사업을 직접 언급한다.",
                    target_keywords=[
                        KeywordSelection(seqno=1, name="Allowed"),
                        KeywordSelection(seqno=999, name="Invented"),
                    ],
                ),
                ConfirmedTag(bqdomain_key="B01", relevance_score=0.8),
            ],
        )
        settings = Settings(min_chunk_text_length=1)
        with self.assertLogs("bq_tagging.flat_tagger", level="INFO") as captured:
            response = await FlatTagger(make_leaves(), llm, settings).tag(
                Chunk("C1", "메모리 가격이 올랐다")
            )

        self.assertEqual(response.tagging_status, "TAGGED")
        self.assertEqual(response.bqdomain_keys, ["C07", "B01"])
        self.assertEqual(response.lv1_bqdomain_keys, ["C", "B"])
        # 임계값 아래인 D01 은 확정 호출에 실리지 않는다.
        self.assertEqual(llm.confirm_calls, [["C07", "B01"]])
        # 전체 후보가 한 번에 선별 호출로 들어간다.
        self.assertEqual(llm.selection_calls, [["C07", "B01", "D01"]])
        self.assertEqual(response.llm_call_count, 2)
        # 허용 목록에 없는 키워드는 버려진다.
        self.assertEqual(response.target_keywords, ["Allowed"])
        detail = response.bq_tag_details[0]
        self.assertTrue(detail.evidence_verified)
        self.assertEqual(detail.leaf_entity_nm, "memory solution")
        self.assertTrue(
            any("paths=제품 > memory solution || 회사 > 고객" in line for line in captured.output)
        )

    async def test_confirmation_can_drop_a_shortlisted_candidate(self) -> None:
        llm = FakeLLM(
            {"C07": 0.9, "B01": 0.8},
            [
                ConfirmedTag(bqdomain_key="C07", relevance_score=0.9),
                ConfirmedTag(bqdomain_key="B01", relevance_score=0.1),
            ],
        )
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=1, leaf_threshold=0.5)
        ).tag(Chunk("C1", "text"))
        self.assertEqual(response.bqdomain_keys, ["C07"])

    async def test_shortlist_is_capped_and_sorted(self) -> None:
        llm = FakeLLM(
            {"C07": 0.7, "B01": 0.9, "D01": 0.8},
            [
                ConfirmedTag(bqdomain_key="B01", relevance_score=0.9),
                ConfirmedTag(bqdomain_key="D01", relevance_score=0.8),
            ],
        )
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=1, max_bq_tags_per_chunk=2)
        ).tag(Chunk("C1", "text"))
        self.assertEqual(llm.confirm_calls, [["B01", "D01"]])
        self.assertEqual(response.bqdomain_keys, ["B01", "D01"])

    async def test_no_candidate_above_threshold_skips_confirmation(self) -> None:
        llm = FakeLLM({"C07": 0.1, "B01": 0.2}, [])
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "text"))
        self.assertEqual(response.tagging_status, "UNTAGGED")
        self.assertEqual(llm.confirm_calls, [])
        self.assertEqual(response.llm_call_count, 1)

    async def test_invented_evidence_is_flagged_unverified(self) -> None:
        llm = FakeLLM(
            {"C07": 0.9},
            [
                ConfirmedTag(
                    bqdomain_key="C07",
                    relevance_score=0.9,
                    evidence=["원문에 없는 문장"],
                )
            ],
        )
        with self.assertLogs("bq_tagging.flat_tagger", level="WARNING") as captured:
            response = await FlatTagger(
                make_leaves(), llm, Settings(min_chunk_text_length=1)
            ).tag(Chunk("C1", "메모리 가격이 올랐다"))
        self.assertFalse(response.bq_tag_details[0].evidence_verified)
        self.assertTrue(any("근거 미검증" in line for line in captured.output))

    async def test_truncated_evidence_is_deduplicated_and_still_verified(self) -> None:
        llm = FakeLLM(
            {"C07": 0.9},
            [
                ConfirmedTag(
                    bqdomain_key="C07",
                    relevance_score=0.9,
                    evidence=["가" * 300, "가" * 300],
                )
            ],
        )
        response = await FlatTagger(
            make_leaves(),
            llm,
            Settings(min_chunk_text_length=1, max_evidence_per_bq=2, max_evidence_chars=200),
        ).tag(Chunk("C1", "가" * 300))
        detail = response.bq_tag_details[0]
        self.assertEqual(detail.evidence, ["가" * 200])
        self.assertTrue(detail.evidence_verified)

    async def test_rejected_candidates_are_kept_with_reasons(self) -> None:
        llm = FakeLLM(
            {"C07": 0.9, "B01": 0.8, "D01": 0.7},
            [
                ConfirmedTag(bqdomain_key="C07", relevance_score=0.95),
                ConfirmedTag(bqdomain_key="B01", relevance_score=0.2),
                # D01 은 확정 응답에 아예 등장하지 않는다.
            ],
        )
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "text"))

        self.assertEqual(response.bqdomain_keys, ["C07"])
        by_key = {item.bqdomain_key: item for item in response.bq_candidates}
        self.assertEqual(len(by_key), 3)

        self.assertTrue(by_key["C07"].accepted)
        self.assertIsNone(by_key["C07"].reject_reason)
        self.assertEqual(by_key["C07"].rank_no, 1)
        self.assertEqual(by_key["C07"].select_score, 0.9)
        self.assertEqual(by_key["C07"].confirm_score, 0.95)

        self.assertFalse(by_key["B01"].accepted)
        self.assertEqual(by_key["B01"].reject_reason, "BELOW_THRESHOLD")
        self.assertEqual(by_key["B01"].confirm_score, 0.2)

        self.assertFalse(by_key["D01"].accepted)
        self.assertEqual(by_key["D01"].reject_reason, "NOT_RETURNED")
        self.assertIsNone(by_key["D01"].confirm_score)
        self.assertEqual(by_key["D01"].name_path, "기타")

    async def test_shortlist_cap_bounds_the_candidate_rows(self) -> None:
        # 선별이 이미 상한을 적용하므로 후보 행도 그 수를 넘지 않는다.
        llm = FakeLLM(
            {"C07": 0.9, "B01": 0.8, "D01": 0.7},
            [ConfirmedTag(bqdomain_key="C07", relevance_score=0.95)],
        )
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=1, max_bq_tags_per_chunk=2)
        ).tag(Chunk("C1", "text"))
        self.assertEqual(
            [item.bqdomain_key for item in response.bq_candidates], ["C07", "B01"]
        )
        self.assertEqual(response.bqdomain_keys, ["C07"])

    async def test_candidate_carries_evidence_and_verification(self) -> None:
        llm = FakeLLM(
            {"C07": 0.9},
            [
                ConfirmedTag(
                    bqdomain_key="C07",
                    relevance_score=0.9,
                    evidence=["원문에 없는 문장"],
                    rationale="이유",
                )
            ],
        )
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "메모리 가격이 올랐다"))
        candidate = response.bq_candidates[0]
        self.assertEqual(candidate.evidence, ["원문에 없는 문장"])
        self.assertEqual(candidate.rationale, "이유")
        self.assertFalse(candidate.evidence_verified)

    async def test_short_text_is_untagged_without_llm(self) -> None:
        llm = FakeLLM({}, [])
        response = await FlatTagger(
            make_leaves(), llm, Settings(min_chunk_text_length=10)
        ).tag(Chunk("C1", "short"))
        self.assertEqual(response.tagging_status, "UNTAGGED")
        self.assertEqual(response.llm_call_count, 0)
        self.assertEqual(llm.selection_calls, [])

    async def test_exhausted_llm_error_becomes_failed(self) -> None:
        class BrokenLLM(FakeLLM):
            async def select_leaves(self, text, leaves):
                raise LLMCallError("bad JSON", attempts=3)

        response = await FlatTagger(
            make_leaves(), BrokenLLM({}, []), Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "valid text"))
        self.assertEqual(response.tagging_status, "FAILED")
        self.assertEqual(response.llm_call_count, 3)
        self.assertIn("bad JSON", response.error or "")

    async def test_exhausted_rate_limit_remains_pending(self) -> None:
        class RateLimitedLLM(FakeLLM):
            async def select_leaves(self, text, leaves):
                raise LLMCallError("rate limited", attempts=3, pending=True)

        response = await FlatTagger(
            make_leaves(), RateLimitedLLM({}, []), Settings(min_chunk_text_length=1)
        ).tag(Chunk("C1", "valid text"))
        self.assertEqual(response.tagging_status, "PENDING")


if __name__ == "__main__":
    unittest.main()
