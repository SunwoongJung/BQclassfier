"""DFS classifier that always recurses into a selected node's children."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from .bq_tree import BQTree
from .config import Settings
from .llm_client import LLMCallError, TaggingLLM
from .models import (
    BQNode,
    BQTagDetail,
    Chunk,
    IntermediateResponse,
    KeywordSelection,
    LLMCallLog,
    LLMEvaluation,
    LeafResponse,
    TagResponse,
    TaggingStatus,
)


LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class _CallMetrics:
    calls: int = 0
    latency_ms: float = 0.0
    retries: int = 0
    logs: list[LLMCallLog] = field(default_factory=list)

    def add(self, attempts: int, latency_ms: float = 0.0) -> None:
        self.calls += attempts
        self.latency_ms += latency_ms
        self.retries += max(0, attempts - 1)

    def add_evaluation(
        self,
        evaluation: LLMEvaluation,
        *,
        node_bqdomain_key: str | None,
        node_depth: int,
        node_type: str,
        result_status: str,
        relevance_score: float | None,
    ) -> None:
        self.add(evaluation.attempts, evaluation.latency_ms)
        for attempt in evaluation.attempt_logs:
            self.logs.append(
                LLMCallLog(
                    node_bqdomain_key=node_bqdomain_key,
                    node_depth=node_depth,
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

    def add_error(
        self,
        error: LLMCallError,
        *,
        node_bqdomain_key: str | None,
        node_depth: int,
        node_type: str,
    ) -> None:
        latency_ms = sum(item.latency_ms for item in error.attempt_logs)
        self.add(error.attempts, latency_ms)
        last_index = len(error.attempt_logs) - 1
        for index, attempt in enumerate(error.attempt_logs):
            self.logs.append(
                LLMCallLog(
                    node_bqdomain_key=node_bqdomain_key,
                    node_depth=node_depth,
                    node_type=node_type,
                    llm_model=attempt.model,
                    prompt_tokens=attempt.prompt_tokens,
                    completion_tokens=attempt.completion_tokens,
                    latency_ms=attempt.latency_ms,
                    result_status="FAILED" if index == last_index else "RETRIED",
                    error_message=attempt.error_message,
                )
            )


class DfsTagger:
    def __init__(self, tree: BQTree, llm: TaggingLLM, settings: Settings):
        self.tree = tree
        self.llm = llm
        self.settings = settings

    async def tag(self, chunk: Chunk) -> TagResponse:
        metrics = _CallMetrics()
        text = chunk.text.strip()
        preview = " ".join(text.split())[: self.settings.log_chunk_preview_chars]
        LOGGER.info(
            "청크 판정 시작 | chunk=%s | text=%s",
            chunk.chunk_id,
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
            details = await self._dfs(
                text, list(self.tree.roots), metrics, parent_key=None, chunk_id=chunk.chunk_id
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

    async def _dfs(
        self,
        text: str,
        candidates: list[BQNode],
        metrics: _CallMetrics,
        parent_key: str | None,
        chunk_id: str,
    ) -> list[BQTagDetail]:
        if not candidates:
            return []
        try:
            evaluation = await self.llm.select_children(text, candidates)
        except LLMCallError as exc:
            metrics.add_error(
                exc,
                node_bqdomain_key=parent_key,
                node_depth=candidates[0].depth,
                node_type="INTERMEDIATE",
            )
            raise
        response = evaluation.value
        if not isinstance(response, IntermediateResponse):
            raise TypeError("intermediate LLM call returned the wrong response type")
        by_key = {node.key: node for node in candidates}
        selected: list[tuple[BQNode, float]] = []
        best_scores: dict[str, float] = {}
        for choice in response.results:
            if choice.bqdomain_key not in by_key:
                continue
            best_scores[choice.bqdomain_key] = max(
                choice.relevance_score, best_scores.get(choice.bqdomain_key, 0.0)
            )
        for key, score in best_scores.items():
            if score >= self.settings.intermediate_threshold:
                selected.append((by_key[key], score))
        metrics.add_evaluation(
            evaluation,
            node_bqdomain_key=parent_key,
            node_depth=candidates[0].depth,
            node_type="INTERMEDIATE",
            result_status="TAGGED" if selected else "PRUNED",
            relevance_score=max(best_scores.values(), default=None),
        )
        LOGGER.info(
            "DFS 판정 | chunk=%s | depth=%s | parent=%s | candidates=%s | selected=%s | scores=%s | pruned=%s",
            chunk_id,
            candidates[0].depth,
            parent_key or "ROOT",
            [node.key for node in candidates],
            [node.key for node, _ in selected],
            [round(score, 3) for _, score in selected],
            len(candidates) - len(selected),
            extra={
                "chunk_id": chunk_id,
                "depth": candidates[0].depth,
                "parent_bqdomain_key": parent_key,
                "candidate_count": len(candidates),
                "selected_keys": [node.key for node, _ in selected],
                "selected_scores": [score for _, score in selected],
                "pruned_count": len(candidates) - len(selected),
            },
        )

        async def descend(node: BQNode) -> list[BQTagDetail]:
            if node.is_leaf or node.depth >= self.tree.max_depth:
                detail = await self._evaluate_leaf(text, node, metrics, chunk_id)
                return [detail] if detail else []
            return await self._dfs(
                text, node.children, metrics, parent_key=node.key, chunk_id=chunk_id
            )

        branches = await asyncio.gather(
            *(descend(node) for node, _ in selected), return_exceptions=True
        )
        errors = [branch for branch in branches if isinstance(branch, Exception)]
        if errors:
            if all(isinstance(error, LLMCallError) and error.pending for error in errors):
                raise LLMCallError(
                    f"{len(errors)} DFS branch(es) rate limited",
                    attempts=0,
                    pending=True,
                )
            raise RuntimeError(
                f"{len(errors)} DFS branch(es) failed: {errors[0]}"
            ) from errors[0]
        return [detail for branch in branches for detail in branch]  # type: ignore[union-attr]

    async def _evaluate_leaf(
        self, text: str, node: BQNode, metrics: _CallMetrics, chunk_id: str
    ) -> BQTagDetail | None:
        try:
            evaluation = await self.llm.evaluate_leaf(text, node)
        except LLMCallError as exc:
            metrics.add_error(
                exc,
                node_bqdomain_key=node.key,
                node_depth=node.depth,
                node_type="LEAF",
            )
            raise
        response = evaluation.value
        if not isinstance(response, LeafResponse):
            raise TypeError("leaf LLM call returned the wrong response type")
        if response.relevance_score < self.settings.leaf_threshold:
            metrics.add_evaluation(
                evaluation,
                node_bqdomain_key=node.key,
                node_depth=node.depth,
                node_type="LEAF",
                result_status="PRUNED",
                relevance_score=response.relevance_score,
            )
            LOGGER.info(
                "최종 판정 | chunk=%s | bq=%s | score=%.3f | accepted=false",
                chunk_id,
                node.key,
                response.relevance_score,
                extra={"chunk_id": chunk_id, "depth": node.depth},
            )
            return None

        allowed = {(item.seqno, item.name) for item in node.keywords}
        selected: list[KeywordSelection] = []
        seen: set[tuple[int, str]] = set()
        for keyword in response.target_keywords:
            identity = (keyword.seqno, keyword.name)
            if identity in allowed and identity not in seen:
                selected.append(keyword)
                seen.add(identity)
            if len(selected) >= self.settings.max_keywords_per_bq:
                break
        detail = BQTagDetail(
            bqdomain_key=node.key,
            bqdomain_nm=node.name,
            leaf_entity_nm=node.name,
            relevance_score=response.relevance_score,
            lv1_bqdomain_key=node.lv1_key,
            lv1_bqdomain_nm=node.lv1_name,
            target_keywords=selected,
        )
        metrics.add_evaluation(
            evaluation,
            node_bqdomain_key=node.key,
            node_depth=node.depth,
            node_type="LEAF",
            result_status="TAGGED",
            relevance_score=response.relevance_score,
        )
        LOGGER.info(
            "최종 판정 | chunk=%s | bq=%s | score=%.3f | keywords=%s | accepted=true",
            chunk_id,
            node.key,
            response.relevance_score,
            [item.name for item in selected],
            extra={"chunk_id": chunk_id, "depth": node.depth},
        )
        return detail

    def _log_selected_paths(self, chunk_id: str, selected_keys: list[str]) -> None:
        paths = [self._key_path(key) for key in selected_keys]
        LOGGER.info(
            "최종 선택 경로 | chunk=%s | paths=%s",
            chunk_id,
            " || ".join(paths) if paths else "NONE",
            extra={"chunk_id": chunk_id, "selected_paths": paths},
        )

    def _key_path(self, leaf_key: str) -> str:
        keys: list[str] = []
        node = self.tree.nodes[leaf_key]
        while True:
            keys.append(node.key)
            if node.parent_key is None:
                break
            node = self.tree.nodes[node.parent_key]
        return " > ".join(reversed(keys))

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
