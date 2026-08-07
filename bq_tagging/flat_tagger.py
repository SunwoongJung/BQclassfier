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
            shortlist = await self._select(text, metrics, chunk.chunk_id)
            details = (
                await self._confirm(text, shortlist, metrics, chunk.chunk_id)
                if shortlist
                else []
            )
            details.sort(key=lambda item: item.relevance_score, reverse=True)
            details = details[: self.settings.max_bq_tags_per_chunk]
            response = self._response(chunk.chunk_id, details, metrics)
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
    ) -> list[BQLeaf]:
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
        shortlist = [self.by_key[item.bqdomain_key] for item in ranked]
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
            [leaf.key for leaf in shortlist],
            [round(item.relevance_score, 3) for item in ranked],
            extra={
                "chunk_id": chunk_id,
                "candidate_count": len(self.leaves),
                "shortlist_keys": [leaf.key for leaf in shortlist],
                "shortlist_scores": [item.relevance_score for item in ranked],
            },
        )
        return shortlist

    async def _confirm(
        self, text: str, shortlist: list[BQLeaf], metrics: _CallMetrics, chunk_id: str
    ) -> list[BQTagDetail]:
        try:
            evaluation = await self.llm.confirm_leaves(text, shortlist)
        except LLMCallError as exc:
            metrics.add_error(exc, node_type=CONFIRM)
            raise
        response = evaluation.value
        if not isinstance(response, ConfirmationResponse):
            raise TypeError("confirmation LLM call returned the wrong response type")
        details: list[BQTagDetail] = []
        for item in response.results:
            leaf = self.by_key[item.bqdomain_key]
            if item.relevance_score < self.settings.leaf_threshold:
                LOGGER.info(
                    "최종 판정 | chunk=%s | bq=%s | score=%.3f | accepted=false",
                    chunk_id,
                    leaf.key,
                    item.relevance_score,
                    extra={"chunk_id": chunk_id},
                )
                continue
            evidence, verified = self._verify_evidence(text, item.evidence)
            detail = BQTagDetail(
                bqdomain_key=leaf.key,
                bqdomain_nm=leaf.name,
                leaf_entity_nm=leaf.leaf_entity_nm or leaf.name,
                relevance_score=item.relevance_score,
                lv1_bqdomain_key=leaf.lv1_key,
                lv1_bqdomain_nm=leaf.lv1_name,
                target_keywords=self._allowed_keywords(leaf, item.target_keywords),
                evidence=evidence,
                rationale=_normalize(item.rationale)[: self.settings.max_rationale_chars],
                evidence_verified=verified,
            )
            details.append(detail)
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
            result_status="TAGGED" if details else "PRUNED",
            relevance_score=max((item.relevance_score for item in details), default=None),
        )
        return details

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
        chunk_id: str, details: list[BQTagDetail], metrics: _CallMetrics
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
