"""Validated physical schema mapping loaded from a standalone JSON file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Identifier = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_$#]*$", min_length=1),
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MilvusFields(StrictModel):
    chunk_id: Identifier
    text: Identifier
    document_id: Identifier | None = None
    metadata: dict[str, Identifier] = Field(default_factory=dict)


class MilvusSchema(StrictModel):
    collection: Identifier
    fields: MilvusFields


class OracleTables(StrictModel):
    bq_domain: Identifier
    bq_keyword_map: Identifier
    bq_keyword: Identifier
    tag_summary: Identifier
    bq_tag: Identifier
    target_keyword: Identifier
    batch_log: Identifier


class BQDomainColumns(StrictModel):
    key: Identifier
    parent_key: Identifier
    name: Identifier
    active: Identifier | None = None
    business_query: Identifier | None = None
    description: Identifier | None = None
    include_criteria: Identifier | None = None
    exclude_criteria: Identifier | None = None


class KeywordMapColumns(StrictModel):
    bq_key: Identifier
    keyword_seqno: Identifier


class KeywordColumns(StrictModel):
    seqno: Identifier
    name: Identifier
    deleted: Identifier | None = None


class TagSummaryColumns(StrictModel):
    chunk_id: Identifier
    status: Identifier
    llm_call_count: Identifier
    tagged_at: Identifier
    error: Identifier


class BQTagColumns(StrictModel):
    chunk_id: Identifier
    bq_key: Identifier
    bq_name: Identifier
    leaf_name: Identifier
    relevance_score: Identifier
    lv1_key: Identifier
    lv1_name: Identifier


class TargetKeywordColumns(StrictModel):
    chunk_id: Identifier
    bq_key: Identifier
    seqno: Identifier
    name: Identifier


class BatchLogColumns(StrictModel):
    batch_id: Identifier
    started_at: Identifier
    finished_at: Identifier
    summary_json: Identifier


class OracleColumns(StrictModel):
    bq_domain: BQDomainColumns
    keyword_map: KeywordMapColumns
    keyword: KeywordColumns
    tag_summary: TagSummaryColumns
    bq_tag: BQTagColumns
    target_keyword: TargetKeywordColumns
    batch_log: BatchLogColumns


class OracleFlagValues(StrictModel):
    active: str | int | bool = "Y"
    not_deleted: str | int | bool = "N"


class OracleSchema(StrictModel):
    schema_name: Identifier | None = None
    tables: OracleTables
    columns: OracleColumns
    values: OracleFlagValues = Field(default_factory=OracleFlagValues)

    def table(self, logical_name: str) -> str:
        table_name = getattr(self.tables, logical_name)
        return f"{self.schema_name}.{table_name}" if self.schema_name else table_name


class SchemaMapping(StrictModel):
    version: int = Field(1, ge=1)
    milvus: MilvusSchema
    oracle: OracleSchema

    @classmethod
    def load(cls, path: str | Path) -> "SchemaMapping":
        schema_path = Path(path)
        if not schema_path.exists():
            raise ValueError(f"schema mapping file not found: {schema_path}")
        try:
            data = json.loads(schema_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid schema mapping JSON: {schema_path}: {exc}") from exc
        return cls.model_validate(data)
