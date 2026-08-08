"""External pipeline definition: which tables and columns the inputs come from."""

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


class BQResultColumns(StrictModel):
    """Result columns for one BQ node.

    Only the name is used for judgement; the tree is derived from parent_key.
    """

    key: Identifier
    parent_key: Identifier
    name: Identifier


class OracleBQSource(StrictModel):
    type: Literal["oracle_sql"] = "oracle_sql"
    sql_file: str
    source_table: str = ""
    binds: dict[str, Scalar] = Field(default_factory=dict)
    columns: BQResultColumns


class Sources(StrictModel):
    chunks: OracleChunkSource
    bq: OracleBQSource





class PipelineConfig(StrictModel):
    version: Literal[1] = 1
    sources: Sources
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
        self.read_select_sql(self.sources.chunks.sql_file)
        self.read_select_sql(self.sources.bq.sql_file)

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
