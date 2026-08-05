"""DFS classifier that always recurses into a selected node's children."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from .bq_tree import BQTree
from .config import Settings
from .llm_client import LLMCallError, TaggingLLM
from .models import (
    BQNode,
    BQTagDetail,
    Chunk,
    IntermediateResponse,
    KeywordSelection,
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

    def add(self, attempts: int, latency_ms: float = 0.0) -> None:
        self.calls += attempts
        self.latency_ms += latency_ms
        self.retries += max(0, attempts - 1)


class DfsTagger:
    def __init__(self, tree: BQTree, llm: TaggingLLM, settings: Settings):
        self.tree = tree
        self.llm = llm
        self.settings = settings

    async def tag(self, chunk: Chunk) -> TagResponse:
        metrics = _CallMetrics()
        text = chunk.text.strip()
        if len(text) < self.settings.min_chunk_text_length:
            LOGGER.info(
                "Chunk text is below minimum length",
                extra={"chunk_id": chunk.chunk_id, "tagging_status": "UNTAGGED"},
            )
            return self._response(chunk.chunk_id, [], metrics)
        try:
            details = await self._dfs(text, list(self.tree.roots), metrics, parent_key=None)
            details.sort(key=lambda item: item.relevance_score, reverse=True)
            details = details[: self.settings.max_bq_tags_per_chunk]
            return self._response(chunk.chunk_id, details, metrics)
        except LLMCallError as exc:
            metrics.add(exc.attempts)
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
    ) -> list[BQTagDetail]:
        if not candidates:
            return []
        evaluation = await self.llm.select_children(text, candidates)
        metrics.add(evaluation.attempts, evaluation.latency_ms)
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
        LOGGER.info(
            "BQ candidates evaluated",
            extra={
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
                detail = await self._evaluate_leaf(text, node, metrics)
                return [detail] if detail else []
            return await self._dfs(text, node.children, metrics, parent_key=node.key)

        branches = await asyncio.gather(
            *(descend(node) for node, _ in selected), return_exceptions=True
        )
        errors = [branch for branch in branches if isinstance(branch, Exception)]
        if errors:
            for error in errors:
                if isinstance(error, LLMCallError):
                    metrics.add(error.attempts)
            raise RuntimeError(
                f"{len(errors)} DFS branch(es) failed: {errors[0]}"
            ) from errors[0]
        return [detail for branch in branches for detail in branch]  # type: ignore[union-attr]

    async def _evaluate_leaf(
        self, text: str, node: BQNode, metrics: _CallMetrics
    ) -> BQTagDetail | None:
        evaluation = await self.llm.evaluate_leaf(text, node)
        metrics.add(evaluation.attempts, evaluation.latency_ms)
        response = evaluation.value
        if not isinstance(response, LeafResponse):
            raise TypeError("leaf LLM call returned the wrong response type")
        if response.relevance_score < self.settings.leaf_threshold:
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
        return BQTagDetail(
            bqdomain_key=node.key,
            bqdomain_nm=node.name,
            leaf_entity_nm=node.name,
            relevance_score=response.relevance_score,
            lv1_bqdomain_key=node.lv1_key,
            lv1_bqdomain_nm=node.lv1_name,
            target_keywords=selected,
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
        )

    @staticmethod
    def _failed(chunk_id: str, metrics: _CallMetrics, exc: Exception) -> TagResponse:
        return TagResponse(
            chunk_id=chunk_id,
            tagging_status=TaggingStatus.FAILED,
            llm_call_count=metrics.calls,
            llm_latency_ms=metrics.latency_ms,
            retry_count=metrics.retries,
            error=f"{type(exc).__name__}: {exc}",
        )
