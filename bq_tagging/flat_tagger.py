"""Two-call classifier: shortlist the whole taxonomy, then confirm the shortlist.

The BQ hierarchy arrives as terminal paths that already carry their ancestors, so
there is no tree to walk. Every chunk costs one selection call over all candidates
plus one confirmation call over the few that survived, instead of one call per
visited node.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .config import Settings
from .llm_client import LLMCallError, TaggingLLM
from .models import (
    BQCandidate,
    BQLeaf,
    BQTagDetail,
    Chunk,
    ConfirmationResponse,
    IntermediateResponse,
    KeywordSelection,
    LLMCallLog,
    LLMEvaluation,
    TagResponse,
    TaggingStatus,
)


LOGGER = logging.getLogger(__name__)

SELECT = "SELECT"
CONFIRM = "CONFIRM"

BELOW_THRESHOLD = "BELOW_THRESHOLD"
NOT_RETURNED = "NOT_RETURNED"


@dataclass(slots=True)
class _Judged:
    """A shortlisted leaf plus the confirmation verdict, kept even when rejected."""

    leaf: BQLeaf
    select_score: float
    confirm_score: float | None = None
    detail: BQTagDetail | None = None
    reject_reason: str | None = NOT_RETURNED
    evidence: list[str] = field(default_factory=list)
    rationale: str = ""
    evidence_verified: bool = False


def _normalize(value: str) -> str:
    return " ".join(value.split())


@dataclass(slots=True)
class _CallMetrics:
    calls: int = 0
    latency_ms: float = 0.0
    retries: int = 0
    logs: list[LLMCallLog] = field(default_factory=list)

    def add_evaluation(
        self,
        evaluation: LLMEvaluation,
        *,
        node_type: str,
        result_status: str,
        relevance_score: float | None,
    ) -> None:
        self.calls += evaluation.attempts
        self.latency_ms += evaluation.latency_ms
        self.retries += max(0, evaluation.attempts - 1)
        for attempt in evaluation.attempt_logs:
            self.logs.append(
                LLMCallLog(
                    node_bqdomain_key=None,
                    node_depth=1,
                    node_type=node_type,
                    llm_model=attempt.model,
                    prompt_tokens=attempt.prompt_tokens,
                    completion_tokens=attempt.completion_tokens,
                    latency_ms=attempt.latency_ms,
                    result_status="RETRIED" if attempt.error_message else result_status,
                    relevance_score=None if attempt.error_message else relevance_score,
                    error_message=attempt.error_message,
                )
            )

    def add_error(self, error: LLMCallError, *, node_type: str) -> None:
        self.calls += error.attempts
        self.latency_ms += sum(item.latency_ms for item in error.attempt_logs)
        self.retries += max(0, error.attempts - 1)
        last_index = len(error.attempt_logs) - 1
        for index, attempt in enumerate(error.attempt_logs):
            self.logs.append(
                LLMCallLog(
                    node_bqdomain_key=None,
                    node_depth=1,
                    node_type=node_type,
                    llm_model=attempt.model,
                    prompt_tokens=attempt.prompt_tokens,
                    completion_tokens=attempt.completion_tokens,
                    latency_ms=attempt.latency_ms,
                    result_status="FAILED" if index == last_index else "RETRIED",
                    error_message=attempt.error_message,
                )
            )


class FlatTagger:
    def __init__(self, leaves: list[BQLeaf], llm: TaggingLLM, settings: Settings):
        self.leaves = leaves
        self.by_key = {leaf.key: leaf for leaf in leaves}
        self.llm = llm
        self.settings = settings

    async def tag(self, chunk: Chunk) -> TagResponse:
        metrics = _CallMetrics()
        text = chunk.text.strip()
        preview = _normalize(text)[: self.settings.log_chunk_preview_chars]
        LOGGER.info(
            "청크 판정 시작 | chunk=%s | candidates=%s | text=%s",
            chunk.chunk_id,
            len(self.leaves),
            preview if self.settings.log_include_chunk_text else "[hidden]",
            extra={"chunk_id": chunk.chunk_id},
        )
        if len(text) < self.settings.min_chunk_text_length:
            self._log_selected_paths(chunk.chunk_id, [])
            LOGGER.info(
                "청크 판정 완료 | chunk=%s | status=UNTAGGED | reason=short_text",
                chunk.chunk_id,
                extra={"chunk_id": chunk.chunk_id, "tagging_status": "UNTAGGED"},
            )
            return self._response(chunk.chunk_id, [], metrics)
        try:
            judged = await self._select(text, metrics, chunk.chunk_id)
            if judged:
                await self._confirm(text, judged, metrics, chunk.chunk_id)
            # 선별이 이미 max_bq_tags_per_chunk 로 자르고 확정은 줄이기만 하므로
            # 여기서 다시 상한을 적용할 필요가 없다.
            accepted = [item for item in judged if item.detail is not None]
            accepted.sort(key=lambda item: item.detail.relevance_score, reverse=True)
            details = [item.detail for item in accepted if item.detail is not None]
            response = self._response(
                chunk.chunk_id, details, metrics, self._candidates(judged)
            )
            self._log_selected_paths(chunk.chunk_id, response.bqdomain_keys)
            LOGGER.info(
                "청크 판정 완료 | chunk=%s | status=%s | bq=%s | keywords=%s | calls=%s",
                chunk.chunk_id,
                response.tagging_status,
                response.bqdomain_keys,
                response.target_keywords,
                response.llm_call_count,
                extra={"chunk_id": chunk.chunk_id, "tagging_status": response.tagging_status},
            )
            return response
        except LLMCallError as exc:
            return self._failed(chunk.chunk_id, metrics, exc)
        except Exception as exc:
            LOGGER.exception("Chunk tagging failed", extra={"chunk_id": chunk.chunk_id})
            return self._failed(chunk.chunk_id, metrics, exc)

    async def _select(
        self, text: str, metrics: _CallMetrics, chunk_id: str
    ) -> list[_Judged]:
        try:
            evaluation = await self.llm.select_leaves(text, self.leaves)
        except LLMCallError as exc:
            metrics.add_error(exc, node_type=SELECT)
            raise
        response = evaluation.value
        if not isinstance(response, IntermediateResponse):
            raise TypeError("selection LLM call returned the wrong response type")
        ranked = sorted(
            (item for item in response.results if item.relevance_score >= self.settings.intermediate_threshold),
            key=lambda item: item.relevance_score,
            reverse=True,
        )[: self.settings.max_bq_tags_per_chunk]
        shortlist = [
            _Judged(leaf=self.by_key[item.bqdomain_key], select_score=item.relevance_score)
            for item in ranked
        ]
        metrics.add_evaluation(
            evaluation,
            node_type=SELECT,
            result_status="TAGGED" if shortlist else "PRUNED",
            relevance_score=max((item.relevance_score for item in ranked), default=None),
        )
        LOGGER.info(
            "후보 선별 | chunk=%s | candidates=%s | returned=%s | shortlist=%s | scores=%s",
            chunk_id,
            len(self.leaves),
            len(response.results),
            [item.leaf.key for item in shortlist],
            [round(item.select_score, 3) for item in shortlist],
            extra={
                "chunk_id": chunk_id,
                "candidate_count": len(self.leaves),
                "shortlist_keys": [item.leaf.key for item in shortlist],
                "shortlist_scores": [item.select_score for item in shortlist],
            },
        )
        return shortlist

    async def _confirm(
        self, text: str, shortlist: list[_Judged], metrics: _CallMetrics, chunk_id: str
    ) -> None:
        try:
            evaluation = await self.llm.confirm_leaves(
                text, [item.leaf for item in shortlist]
            )
        except LLMCallError as exc:
            metrics.add_error(exc, node_type=CONFIRM)
            raise
        response = evaluation.value
        if not isinstance(response, ConfirmationResponse):
            raise TypeError("confirmation LLM call returned the wrong response type")
        judged_by_key = {item.leaf.key: item for item in shortlist}
        accepted_scores: list[float] = []
        for item in response.results:
            judged = judged_by_key.get(item.bqdomain_key)
            if judged is None:
                continue
            leaf = judged.leaf
            judged.confirm_score = item.relevance_score
            evidence, verified = self._verify_evidence(text, item.evidence)
            judged.evidence = evidence
            judged.rationale = _normalize(item.rationale)[
                : self.settings.max_rationale_chars
            ]
            judged.evidence_verified = verified
            if item.relevance_score < self.settings.leaf_threshold:
                judged.reject_reason = BELOW_THRESHOLD
                LOGGER.info(
                    "최종 판정 | chunk=%s | bq=%s | score=%.3f | accepted=false",
                    chunk_id,
                    leaf.key,
                    item.relevance_score,
                    extra={"chunk_id": chunk_id},
                )
                continue
            judged.reject_reason = None
            judged.detail = BQTagDetail(
                bqdomain_key=leaf.key,
                bqdomain_nm=leaf.name,
                leaf_entity_nm=leaf.leaf_entity_nm or leaf.name,
                relevance_score=item.relevance_score,
                lv1_bqdomain_key=leaf.lv1_key,
                lv1_bqdomain_nm=leaf.lv1_name,
                target_keywords=self._allowed_keywords(leaf, item.target_keywords),
                evidence=evidence,
                rationale=judged.rationale,
                evidence_verified=verified,
            )
            detail = judged.detail
            accepted_scores.append(item.relevance_score)
            LOGGER.info(
                "최종 판정 | chunk=%s | bq=%s | score=%.3f | keywords=%s | accepted=true"
                " | evidence_verified=%s | rationale=%s",
                chunk_id,
                leaf.key,
                item.relevance_score,
                [keyword.name for keyword in detail.target_keywords],
                verified,
                detail.rationale or "-",
                extra={
                    "chunk_id": chunk_id,
                    "evidence": evidence,
                    "evidence_verified": verified,
                },
            )
            if evidence and not verified:
                LOGGER.warning(
                    "근거 미검증 | chunk=%s | bq=%s | evidence=%s",
                    chunk_id,
                    leaf.key,
                    evidence,
                    extra={"chunk_id": chunk_id, "evidence_verified": False},
                )
        metrics.add_evaluation(
            evaluation,
            node_type=CONFIRM,
            result_status="TAGGED" if accepted_scores else "PRUNED",
            relevance_score=max(accepted_scores, default=None),
        )

    @staticmethod
    def _candidates(judged: list[_Judged]) -> list[BQCandidate]:
        return [
            BQCandidate(
                bqdomain_key=item.leaf.key,
                bqdomain_nm=item.leaf.name,
                name_path=item.leaf.path_text,
                rank_no=rank,
                select_score=item.select_score,
                confirm_score=item.confirm_score,
                accepted=item.detail is not None,
                reject_reason=item.reject_reason,
                evidence=item.evidence,
                rationale=item.rationale,
                evidence_verified=item.evidence_verified,
            )
            for rank, item in enumerate(judged, start=1)
        ]

    def _allowed_keywords(
        self, leaf: BQLeaf, selected: list[KeywordSelection]
    ) -> list[KeywordSelection]:
        allowed = {(item.seqno, item.name) for item in leaf.keywords}
        keywords: list[KeywordSelection] = []
        seen: set[tuple[int, str]] = set()
        for keyword in selected:
            identity = (keyword.seqno, keyword.name)
            if identity in allowed and identity not in seen:
                keywords.append(keyword)
                seen.add(identity)
            if len(keywords) >= self.settings.max_keywords_per_bq:
                break
        return keywords

    def _verify_evidence(self, text: str, quotes: list[str]) -> tuple[list[str], bool]:
        """Keep whitespace-normalized quotes and report whether all are verbatim.

        Truncating a quote keeps a prefix, so a truncated quote is still a substring
        of the chunk whenever the original one was.
        """
        normalized_text = _normalize(text)
        evidence: list[str] = []
        for quote in quotes:
            cleaned = _normalize(quote)[: self.settings.max_evidence_chars]
            if cleaned and cleaned not in evidence:
                evidence.append(cleaned)
            if len(evidence) >= self.settings.max_evidence_per_bq:
                break
        verified = bool(evidence) and all(quote in normalized_text for quote in evidence)
        return evidence, verified

    def _log_selected_paths(self, chunk_id: str, selected_keys: list[str]) -> None:
        paths = [self.by_key[key].path_text for key in selected_keys]
        LOGGER.info(
            "최종 선택 경로 | chunk=%s | paths=%s",
            chunk_id,
            " || ".join(paths) if paths else "NONE",
            extra={"chunk_id": chunk_id, "selected_paths": paths},
        )

    @staticmethod
    def _response(
        chunk_id: str,
        details: list[BQTagDetail],
        metrics: _CallMetrics,
        candidates: list[BQCandidate] | None = None,
    ) -> TagResponse:
        keyword_names = list(
            dict.fromkeys(keyword.name for detail in details for keyword in detail.target_keywords)
        )
        return TagResponse(
            chunk_id=chunk_id,
            tagging_status=TaggingStatus.TAGGED if details else TaggingStatus.UNTAGGED,
            bqdomain_keys=[detail.bqdomain_key for detail in details],
            lv1_bqdomain_keys=list(dict.fromkeys(detail.lv1_bqdomain_key for detail in details)),
            target_keywords=keyword_names,
            bq_tag_details=details,
            llm_call_count=metrics.calls,
            llm_latency_ms=metrics.latency_ms,
            retry_count=metrics.retries,
            llm_call_logs=list(metrics.logs),
            bq_candidates=list(candidates or []),
        )

    @staticmethod
    def _failed(chunk_id: str, metrics: _CallMetrics, exc: Exception) -> TagResponse:
        status = (
            TaggingStatus.PENDING
            if isinstance(exc, LLMCallError) and exc.pending
            else TaggingStatus.FAILED
        )
        return TagResponse(
            chunk_id=chunk_id,
            tagging_status=status,
            llm_call_count=metrics.calls,
            llm_latency_ms=metrics.latency_ms,
            retry_count=metrics.retries,
            error=f"{type(exc).__name__}: {exc}",
            llm_call_logs=list(metrics.logs),
        )
