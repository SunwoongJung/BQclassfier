"""Data models shared by the tree, tagger, and external adapters."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: str
    text: str
    doc_id: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TargetKeyword:
    seqno: int
    name: str


@dataclass(frozen=True, slots=True)
class BQDomain:
    key: str
    parent_key: str | None
    name: str
    keywords: tuple[TargetKeyword, ...] = ()
    business_query: str = ""
    description: str = ""
    include_criteria: tuple[str, ...] = ()
    exclude_criteria: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BQLeaf:
    """One terminal BQ path, the unit the classifier scores.

    VUI_BQDOMAIN_HGIERARCHY stores one row per terminal path with its ancestors
    already flattened, so nothing here has to be derived from a parent chain.
    """

    key: str
    name: str
    leaf_entity_nm: str = ""
    lv1_key: str = ""
    lv1_name: str = ""
    name_path: str = ""
    business_query: str = ""
    description: str = ""
    keywords: tuple[TargetKeyword, ...] = ()

    @property
    def path_text(self) -> str:
        return self.name_path or self.name


@dataclass(slots=True)
class BQNode:
    key: str
    parent_key: str | None
    name: str
    keywords: tuple[TargetKeyword, ...] = ()
    business_query: str = ""
    description: str = ""
    include_criteria: tuple[str, ...] = ()
    exclude_criteria: tuple[str, ...] = ()
    children: list["BQNode"] = field(default_factory=list)
    depth: int = 0
    path: tuple[str, ...] = ()
    lv1_key: str = ""
    lv1_name: str = ""

    @property
    def is_leaf(self) -> bool:
        return not self.children

    @property
    def path_text(self) -> str:
        return " > ".join(self.path)


class IntermediateChoice(BaseModel):
    bqdomain_key: str
    relevance_score: float = Field(ge=0.0, le=1.0)


class IntermediateResponse(BaseModel):
    results: list[IntermediateChoice] = Field(default_factory=list)


class KeywordSelection(BaseModel):
    seqno: int
    name: str


class ConfirmedTag(BaseModel):
    bqdomain_key: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)
    rationale: str = ""
    target_keywords: list[KeywordSelection] = Field(default_factory=list)


class ConfirmationResponse(BaseModel):
    results: list[ConfirmedTag] = Field(default_factory=list)


@dataclass(frozen=True, slots=True)
class LLMAttempt:
    model: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = 0.0
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class LLMEvaluation:
    value: "IntermediateResponse | ConfirmationResponse"
    attempts: int = 1
    latency_ms: float = 0.0
    attempt_logs: tuple[LLMAttempt, ...] = ()


class TaggingStatus(StrEnum):
    PENDING = "PENDING"
    TAGGED = "TAGGED"
    UNTAGGED = "UNTAGGED"
    FAILED = "FAILED"


class BQTagDetail(BaseModel):
    bqdomain_key: str
    bqdomain_nm: str
    leaf_entity_nm: str
    relevance_score: float = Field(ge=0.0, le=1.0)
    lv1_bqdomain_key: str
    lv1_bqdomain_nm: str
    target_keywords: list[KeywordSelection] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    rationale: str = ""
    evidence_verified: bool = False


class BQCandidate(BaseModel):
    """One shortlisted path and what happened to it.

    Rejected candidates are kept so the review UI can answer why a tag was not
    applied, which the accepted-only detail rows cannot.
    """

    bqdomain_key: str
    bqdomain_nm: str
    name_path: str = ""
    rank_no: int = Field(ge=1)
    select_score: float = Field(ge=0.0, le=1.0)
    confirm_score: float | None = Field(default=None, ge=0.0, le=1.0)
    accepted: bool = False
    reject_reason: str | None = None
    evidence: list[str] = Field(default_factory=list)
    rationale: str = ""
    evidence_verified: bool = False


class LLMCallLog(BaseModel):
    node_bqdomain_key: str | None = None
    node_depth: int = Field(ge=1)
    node_type: str
    llm_model: str
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_ms: float = Field(ge=0.0)
    result_status: str
    relevance_score: float | None = Field(default=None, ge=0.0, le=1.0)
    error_message: str | None = None


class TagResponse(BaseModel):
    model_config = ConfigDict(use_enum_values=True)

    chunk_id: str
    tagging_status: TaggingStatus
    bqdomain_keys: list[str] = Field(default_factory=list)
    lv1_bqdomain_keys: list[str] = Field(default_factory=list)
    target_keywords: list[str] = Field(default_factory=list)
    bq_tag_details: list[BQTagDetail] = Field(default_factory=list)
    llm_call_count: int = 0
    tagged_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    error: str | None = None
    llm_latency_ms: float = Field(default=0.0, exclude=True)
    retry_count: int = Field(default=0, exclude=True)
    llm_call_logs: list[LLMCallLog] = Field(default_factory=list, exclude=True)
    bq_candidates: list[BQCandidate] = Field(default_factory=list, exclude=True)
