"""Level-by-level BFS classification in either direction.

One LLM call compares every candidate at one level against each other, so the
call count is the tree depth rather than the node count. The model returns only
the top N, which keeps the output fixed no matter how wide a level is — scoring
every candidate would make decode time grow with the taxonomy.

FORWARD  starts at level 1 and walks down through the survivors' children.
BACKWARD starts at the deepest level and walks up through the survivors' parents,
         so a wrong call high in the tree cannot delete a whole subtree. Terminal
         nodes shallower than the deepest level join at their own level, which is
         what keeps uneven branches from being skipped.
"""

from __future__ import annotations

import logging
from time import perf_counter

from .config import Settings
from .hierarchy import Hierarchy, HierarchyNode
from .llm_client import LLMCallError, TaggingLLM
from .models import (
    BACKWARD,
    Chunk,
    ChunkResult,
    FORWARD,
    LevelStep,
    RunSettings,
    ScoredNode,
    TaggingStatus,
)


LOGGER = logging.getLogger(__name__)


def _normalize(value: str) -> str:
    return " ".join(value.split())


class BfsTagger:
    def __init__(
        self,
        hierarchy: Hierarchy,
        llm: TaggingLLM,
        settings: Settings,
        run: RunSettings,
    ):
        run.validate()
        self.hierarchy = hierarchy
        self.llm = llm
        self.settings = settings
        self.run = run

    async def tag(self, chunk: Chunk) -> ChunkResult:
        started = perf_counter()
        text = chunk.text.strip()
        preview = _normalize(text)[: self.settings.log_chunk_preview_chars]
        LOGGER.info(
            "청크 판정 시작 | chunk=%s | direction=%s | text=%s",
            chunk.chunk_id,
            self.run.direction,
            preview if self.settings.log_include_chunk_text else "[hidden]",
            extra={"chunk_id": chunk.chunk_id},
        )
        if len(text) < self.settings.min_chunk_text_length:
            LOGGER.info(
                "청크 판정 완료 | chunk=%s | status=UNTAGGED | reason=short_text",
                chunk.chunk_id,
                extra={"chunk_id": chunk.chunk_id},
            )
            return ChunkResult(
                chunk_id=chunk.chunk_id,
                status=TaggingStatus.UNTAGGED,
                elapsed_ms=(perf_counter() - started) * 1000,
            )
        try:
            steps = await self._walk(text, chunk.chunk_id)
            final = self._final_nodes(steps)
            for step in steps:
                for node in step.returned:
                    node.is_final = node.bqdomain_key in {
                        item.bqdomain_key for item in final
                    }
            result = ChunkResult(
                chunk_id=chunk.chunk_id,
                status=TaggingStatus.TAGGED if final else TaggingStatus.UNTAGGED,
                final=final,
                steps=steps,
                llm_call_count=len(steps),
                prompt_tokens=sum(step.prompt_tokens or 0 for step in steps),
                completion_tokens=sum(step.completion_tokens or 0 for step in steps),
                elapsed_ms=(perf_counter() - started) * 1000,
            )
            LOGGER.info(
                "청크 판정 완료 | chunk=%s | status=%s | final=%s | calls=%s",
                chunk.chunk_id,
                result.status,
                result.final_keys,
                result.llm_call_count,
                extra={"chunk_id": chunk.chunk_id},
            )
            return result
        except LLMCallError as exc:
            return self._failed(chunk.chunk_id, exc, started, exc.pending)
        except Exception as exc:
            LOGGER.exception("Chunk tagging failed", extra={"chunk_id": chunk.chunk_id})
            return self._failed(chunk.chunk_id, exc, started, False)

    async def _walk(self, text: str, chunk_id: str) -> list[LevelStep]:
        steps: list[LevelStep] = []
        step_no = 1
        survivors: list[str] = []
        started = False
        levels = (
            range(1, self.hierarchy.max_level + 1)
            if self.run.direction == FORWARD
            else range(self.hierarchy.max_level, 0, -1)
        )
        for level in levels:
            # 후보가 비면 그 레벨은 건너뛴다. 순방향에서 생존자가 없으면 자식도 없어
            # 자연히 종료되고, 역방향에서는 그 레벨에서 끝나는 가지가 아직 합류할 수
            # 있으므로 조기 종료하지 않는다.
            candidates = self._candidates(level, survivors, first=not started)
            if not candidates:
                continue
            step = await self._judge(text, chunk_id, candidates, level, step_no)
            steps.append(step)
            survivors = step.survived_keys
            started = True
            step_no += 1
        return steps

    def _candidates(
        self, level: int, survivors: list[str], *, first: bool
    ) -> list[HierarchyNode]:
        if first:
            return self.hierarchy.at_level(level)
        if self.run.direction == FORWARD:
            return [
                node
                for node in self.hierarchy.children_of(survivors)
                if node.level == level
            ]
        # 역방향은 생존자의 부모를 따라 올라가되, 그 레벨에서 끝나는 가지도 합류시킨다.
        parents = [
            node for node in self.hierarchy.parents_of(survivors) if node.level == level
        ]
        seen = {node.key for node in parents}
        joining = [
            node for node in self.hierarchy.terminals_at_level(level) if node.key not in seen
        ]
        return sorted(parents + joining, key=lambda node: node.key)

    async def _judge(
        self,
        text: str,
        chunk_id: str,
        candidates: list[HierarchyNode],
        level: int,
        step_no: int,
    ) -> LevelStep:
        top_n = min(self.run.top_n, len(candidates))
        evaluation = await self.llm.judge_level(
            text,
            candidates,
            template=self.run.prompt_text,
            top_n=top_n,
            level=level,
            direction=self.run.direction,
        )
        by_key = {node.key: node for node in candidates}
        returned: list[ScoredNode] = []
        for rank, choice in enumerate(evaluation.value.results, start=1):
            node = by_key[choice.bqdomain_key]
            returned.append(
                ScoredNode(
                    bqdomain_key=node.key,
                    bqdomain_nm=node.nm,
                    name_path=node.name_path,
                    level=node.level,
                    relevance_score=choice.relevance_score,
                    rank_no=rank,
                    survived=choice.relevance_score >= self.run.score_threshold,
                    rationale=_normalize(choice.rationale)[:1000],
                )
            )
        attempt = evaluation.attempt_logs[-1] if evaluation.attempt_logs else None
        survived = [node.bqdomain_key for node in returned if node.survived]
        LOGGER.info(
            "레벨 판정 | chunk=%s | step=%s | level=%s | 후보=%s | 반환=%s | 생존=%s | scores=%s",
            chunk_id,
            step_no,
            level,
            len(candidates),
            len(returned),
            len(survived),
            [round(node.relevance_score, 3) for node in returned],
            extra={
                "chunk_id": chunk_id,
                "level": level,
                "candidate_count": len(candidates),
                "survived_keys": survived,
            },
        )
        return LevelStep(
            step_no=step_no,
            level=level,
            candidate_count=len(candidates),
            returned=returned,
            survived_keys=survived,
            llm_model=attempt.model if attempt else "",
            prompt_tokens=attempt.prompt_tokens if attempt else None,
            completion_tokens=attempt.completion_tokens if attempt else None,
            latency_ms=evaluation.latency_ms,
            result_status="OK" if survived else "PRUNED",
        )

    def _final_nodes(self, steps: list[LevelStep]) -> list[ScoredNode]:
        """Deepest survivors whose whole ancestor chain also survived.

        Forward satisfies the chain by construction. Backward is where it matters:
        a node only counts if every ancestor level that was judged kept it, which
        is what makes bottom-up a verification rather than a leaf-only guess.
        """
        survived: dict[int, set[str]] = {
            step.level: set(step.survived_keys) for step in steps
        }
        returned = {
            node.bqdomain_key: node for step in steps for node in step.returned
        }
        for level in sorted(survived, reverse=True):
            chosen = [
                returned[key]
                for key in survived[level]
                if key in returned and self._chain_survived(key, survived)
            ]
            if chosen:
                chosen.sort(key=lambda node: node.relevance_score, reverse=True)
                return chosen[: self.run.top_n]
        return []

    def _chain_survived(self, key: str, survived: dict[int, set[str]]) -> bool:
        for ancestor in self.hierarchy.ancestors_of(key):
            level = self.hierarchy.nodes[ancestor].level
            if level in survived and ancestor not in survived[level]:
                return False
        return True

    def _failed(
        self, chunk_id: str, exc: Exception, started: float, pending: bool
    ) -> ChunkResult:
        return ChunkResult(
            chunk_id=chunk_id,
            status=TaggingStatus.PENDING if pending else TaggingStatus.FAILED,
            error=f"{type(exc).__name__}: {exc}",
            elapsed_ms=(perf_counter() - started) * 1000,
        )
