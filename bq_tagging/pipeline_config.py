"""External pipeline definition: source mappings, SQL files, and output operations."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, StringConstraints


Identifier = Annotated[
    str,
    StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_$#]*$", min_length=1),
]
Scalar = str | int | float | bool | None
_FIRST_WORD = re.compile(r"^\s*([A-Za-z]+)", re.IGNORECASE)
_FORBIDDEN_SELECT_WORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|BEGIN|DECLARE)\b",
    re.IGNORECASE,
)
_BIND_NAME = re.compile(r"(?<!:):([A-Za-z][A-Za-z0-9_]*)")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MilvusFields(StrictModel):
    chunk_id: Identifier
    text: Identifier
    document_id: Identifier | None = None
    metadata: dict[str, Identifier] = Field(default_factory=dict)


class MilvusChunkSource(StrictModel):
    type: Literal["milvus"]
    collection: Identifier
    query_filter: str = ""
    fields: MilvusFields


class ChunkResultColumns(StrictModel):
    chunk_id: Identifier
    text: Identifier
    document_id: Identifier | None = None
    metadata: dict[str, Identifier] = Field(default_factory=dict)


class OracleChunkSource(StrictModel):
    type: Literal["oracle_sql"]
    sql_file: str
    binds: dict[str, Scalar] = Field(default_factory=dict)
    chunk_id_bind: str | None = "chunk_id"
    limit_bind: str | None = "limit"
    columns: ChunkResultColumns


ChunkSource = Annotated[MilvusChunkSource | OracleChunkSource, Field(discriminator="type")]


class BQResultColumns(StrictModel):
    """Result columns for one terminal BQ path.

    The hierarchy view already flattens ancestors onto each row, so lv1 and the
    name path are read directly instead of being derived from a parent chain.
    """

    key: Identifier
    name: Identifier
    lv1_key: Identifier | None = None
    lv1_name: Identifier | None = None
    name_path: Identifier | None = None
    leaf_entity_nm: Identifier | None = None
    keyword_seqno: Identifier | None = None
    keyword_name: Identifier | None = None
    business_query: Identifier | None = None
    description: Identifier | None = None


class OracleBQSource(StrictModel):
    type: Literal["oracle_sql"] = "oracle_sql"
    sql_file: str
    binds: dict[str, Scalar] = Field(default_factory=dict)
    columns: BQResultColumns


class Sources(StrictModel):
    chunks: ChunkSource
    bq: OracleBQSource


class OutputOperation(StrictModel):
    name: str
    sql_file: str
    row_source: Literal[
        "response",
        "bq_details",
        "target_keywords",
        "bq_candidates",
        "llm_calls",
        "batch_summary",
    ]
    binds: dict[str, Scalar] = Field(default_factory=dict)


class OracleSQLOutput(StrictModel):
    type: Literal["oracle_sql"] = "oracle_sql"
    chunk_operations: list[OutputOperation]
    batch_operations: list[OutputOperation] = Field(default_factory=list)


class PipelineConfig(StrictModel):
    version: Literal[1] = 1
    sources: Sources
    output: OracleSQLOutput
    _base_dir: Path = PrivateAttr(default=Path("."))

    @classmethod
    def load(cls, path: str | Path) -> "PipelineConfig":
        config_path = Path(path).resolve()
        if not config_path.exists():
            raise ValueError(f"pipeline config file not found: {config_path}")
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid pipeline config JSON: {config_path}: {exc}") from exc
        config = cls.model_validate(data)
        config._base_dir = config_path.parent
        config.validate_sql_files()
        return config

    def validate_sql_files(self) -> None:
        if isinstance(self.sources.chunks, OracleChunkSource):
            self.read_select_sql(self.sources.chunks.sql_file)
        self.read_select_sql(self.sources.bq.sql_file)
        for operation in [
            *self.output.chunk_operations,
            *self.output.batch_operations,
        ]:
            self.read_dml_sql(operation.sql_file)

    def read_select_sql(self, relative_path: str) -> str:
        sql = self._read_sql(relative_path)
        first_word = _first_word(sql)
        if first_word not in {"SELECT", "WITH"}:
            raise ValueError(f"input SQL must start with SELECT or WITH: {relative_path}")
        if first_word == "WITH" and _FORBIDDEN_SELECT_WORDS.search(sql):
            raise ValueError(f"input WITH SQL contains a non-SELECT statement: {relative_path}")
        return sql

    def read_dml_sql(self, relative_path: str) -> str:
        sql = self._read_sql(relative_path)
        first_word = _first_word(sql)
        if first_word not in {"INSERT", "UPDATE", "DELETE", "MERGE"}:
            raise ValueError(
                f"output SQL must start with INSERT, UPDATE, DELETE, or MERGE: {relative_path}"
            )
        return sql

    def _read_sql(self, relative_path: str) -> str:
        sql_path = (self._base_dir / relative_path).resolve()
        try:
            sql_path.relative_to(self._base_dir)
        except ValueError as exc:
            raise ValueError(f"SQL file must be inside pipeline directory: {relative_path}") from exc
        if not sql_path.exists():
            raise ValueError(f"SQL file not found: {sql_path}")
        sql = sql_path.read_text(encoding="utf-8").strip()
        if sql.endswith(";"):
            sql = sql[:-1].rstrip()
        if not sql or ";" in sql:
            raise ValueError(f"SQL file must contain exactly one statement: {relative_path}")
        return sql


def bind_names(sql: str) -> set[str]:
    return set(_BIND_NAME.findall(sql))


def _first_word(sql: str) -> str:
    without_comments = re.sub(r"/\*.*?\*/|--[^\r\n]*", "", sql, flags=re.DOTALL).lstrip()
    match = _FIRST_WORD.match(without_comments)
    return match.group(1).upper() if match else ""
