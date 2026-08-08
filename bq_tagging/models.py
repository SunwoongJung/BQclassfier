"""Data models shared by the classifier, store, and adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


FORWARD = "FORWARD"
BACKWARD = "BACKWARD"


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: str
    text: str
    doc_id: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)


class LevelChoice(BaseModel):
    """One candidate the model ranked at a level."""

    bqdomain_key: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    rationale: str = ""


class LevelResponse(BaseModel):
    results: list[LevelChoice] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class LLMAttempt:
    model: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0.0
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class LLMEvaluation:
    value: LevelResponse
    attempts: int = 1
    latency_ms: float = 0.0
    attempt_logs: tuple[LLMAttempt, ...] = ()


class TaggingStatus(StrEnum):
    PENDING = "PENDING"
    TAGGED = "TAGGED"
    UNTAGGED = "UNTAGGED"
    FAILED = "FAILED"


class ScoredNode(BaseModel):
    """A candidate with its score and what happened to it."""

    bqdomain_key: str
    bqdomain_nm: str
    name_path: str
    level: int
    relevance_score: float = Field(ge=0.0, le=1.0)
    rank_no: int = Field(ge=1)
    survived: bool = False
    is_final: bool = False
    rationale: str = ""


class LevelStep(BaseModel):
    """One LLM call over one level of candidates."""

    step_no: int = Field(ge=1)
    level: int = Field(ge=1)
    batch_no: int = 1
    candidate_count: int = 0
    returned: list[ScoredNode] = Field(default_factory=list)
    survived_keys: list[str] = Field(default_factory=list)
    llm_model: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0.0
    result_status: str = "OK"
    error_message: str | None = None


class ChunkResult(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    chunk_id: str
    status: TaggingStatus
    final: list[ScoredNode] = Field(default_factory=list)
    steps: list[LevelStep] = Field(default_factory=list)
    llm_call_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    elapsed_ms: float = 0.0
    error: str | None = None
    finished_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def final_keys(self) -> list[str]:
        return [node.bqdomain_key for node in self.final]


@dataclass(slots=True)
class RunSettings:
    """Everything the UI can change, snapshotted onto each run."""

    direction: str = BACKWARD
    score_threshold: float = 0.5
    top_n: int = 5
    max_candidates_per_call: int = 0
    llm_model: str = ""
    prompt_text: str = ""

    def validate(self) -> None:
        if self.direction not in {FORWARD, BACKWARD}:
            raise ValueError(f"direction must be {FORWARD} or {BACKWARD}")
        if not 0.0 <= self.score_threshold <= 1.0:
            raise ValueError("score_threshold must be between 0.0 and 1.0")
        if self.top_n < 1:
            raise ValueError("top_n must be at least 1")
        if self.max_candidates_per_call < 0:
            raise ValueError("max_candidates_per_call must not be negative")
