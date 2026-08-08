"""Oracle input/output adapter driven by external SQL files."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal, ROUND_HALF_DOWN
from time import perf_counter
from typing import Any

from .config import Settings
from .models import BQLeaf, Chunk, TagResponse, TargetKeyword
from .pipeline_config import (
    OracleChunkSource,
    OutputOperation,
    PipelineConfig,
    bind_names,
)


LOGGER = logging.getLogger(__name__)


class OracleRepository:
    def __init__(
        self,
        settings: Settings,
        pipeline: PipelineConfig | None = None,
        pool: Any | None = None,
    ):
        self.settings = settings
        self.pipeline = pipeline or PipelineConfig.load(settings.pipeline_config_path)
        if pool is None:
            try:
                import oracledb
            except ImportError as exc:  # pragma: no cover - depends on runtime installation
                raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from exc
            # No init_oracle_client call: python-oracledb therefore remains in Thin mode.
            pool = oracledb.create_pool(
                user=settings.oracle_user,
                password=settings.oracle_password,
                dsn=settings.oracle_dsn,
                min=1,
                max=settings.max_concurrent_chunks,
                increment=1,
            )
        self._pool = pool

    def test_connection(self) -> float:
        """Acquire a pooled connection and ping Oracle, returning elapsed milliseconds."""
        started = perf_counter()
        with self._pool.acquire() as connection:
            connection.ping()
        return (perf_counter() - started) * 1000

    def load_bq_leaves(self) -> list[BQLeaf]:
        source = self.pipeline.sources.bq
        sql = self.pipeline.read_select_sql(source.sql_file)
        leaves: dict[str, dict[str, Any]] = {}
        LOGGER.info("Oracle BQ query starting | sql_file=%s", source.sql_file)
        with self._pool.acquire() as connection:
            LOGGER.info("Oracle connection acquired | operation=load_bq_leaves")
            with connection.cursor() as cursor:
                cursor.execute(sql, **_bind_values(sql, source.binds))
                LOGGER.info("Oracle BQ query executed; reading rows")
                for raw_row in cursor:
                    row = _row_dict(cursor, raw_row)
                    key = str(_mapped(row, source.columns.key, required=True))
                    current_values = {
                        "name": str(_mapped(row, source.columns.name, required=True)),
                        "leaf_entity_nm": _optional_text(row, source.columns.leaf_entity_nm) or "",
                        "lv1_key": _optional_text(row, source.columns.lv1_key) or "",
                        "lv1_name": _optional_text(row, source.columns.lv1_name) or "",
                        "name_path": _optional_text(row, source.columns.name_path) or "",
                        "business_query": _optional_text(row, source.columns.business_query) or "",
                        "description": _optional_text(row, source.columns.description) or "",
                    }
                    current = leaves.get(key)
                    if current is None:
                        current = {**current_values, "keywords": {}}
                        leaves[key] = current
                    elif any(current[name] != value for name, value in current_values.items()):
                        raise ValueError(f"inconsistent repeated BQ Domain Key: {key}")

                    seqno = _mapped(row, source.columns.keyword_seqno)
                    keyword_name = _mapped(row, source.columns.keyword_name)
                    if seqno is not None and keyword_name is not None:
                        identity = (int(seqno), str(keyword_name))
                        current["keywords"][identity] = TargetKeyword(
                            seqno=identity[0], name=identity[1]
                        )
        result = [
            BQLeaf(
                key=key,
                name=value["name"],
                leaf_entity_nm=value["leaf_entity_nm"],
                lv1_key=value["lv1_key"],
                lv1_name=value["lv1_name"],
                name_path=value["name_path"],
                business_query=value["business_query"],
                description=value["description"],
                keywords=tuple(value["keywords"].values()),
            )
            for key, value in leaves.items()
        ]
        LOGGER.info("Oracle BQ query completed | leaf_count=%s", len(result))
        return result

    def iter_chunks(
        self, *, limit: int | None = None, chunk_id: str | None = None
    ) -> Iterator[Chunk]:
        source = self.pipeline.sources.chunks
        if not isinstance(source, OracleChunkSource):
            raise ValueError("configured chunk source is not oracle_sql")
        sql = self.pipeline.read_select_sql(source.sql_file)
        values = dict(source.binds)
        if source.chunk_id_bind:
            values[source.chunk_id_bind] = chunk_id
        elif chunk_id is not None:
            raise ValueError("--chunk-id requires chunk_id_bind in Oracle chunk source")
        if source.limit_bind:
            values[source.limit_bind] = limit
        emitted = 0
        LOGGER.info(
            "Oracle chunk query starting | sql_file=%s | limit=%s | chunk_id=%s",
            source.sql_file,
            limit,
            chunk_id,
        )
        with self._pool.acquire() as connection:
            LOGGER.info("Oracle connection acquired | operation=iter_chunks")
            with connection.cursor() as cursor:
                cursor.arraysize = self.settings.chunk_read_batch_size
                cursor.execute(sql, **_bind_values(sql, values))
                LOGGER.info("Oracle chunk query executed; reading rows")
                for raw_row in cursor:
                    row = _row_dict(cursor, raw_row)
                    current_chunk_id = str(
                        _mapped(row, source.columns.chunk_id, required=True)
                    )
                    if chunk_id is not None and current_chunk_id != chunk_id:
                        continue
                    if limit is not None and emitted >= limit:
                        break
                    yield Chunk(
                        chunk_id=current_chunk_id,
                        text=_optional_text(row, source.columns.text, required=True) or "",
                        doc_id=_optional_text(row, source.columns.document_id),
                        metadata={
                            logical_name: _mapped(row, result_column)
                            for logical_name, result_column in source.columns.metadata.items()
                            if _mapped(row, result_column) is not None
                        },
                    )
                    emitted += 1
        LOGGER.info("Oracle chunk query completed | chunk_count=%s", emitted)

    def save_tag_response(self, response: TagResponse, batch_id: str = "") -> None:
        rows_by_source = _tag_rows(response, batch_id=batch_id)
        operations = self.pipeline.output.chunk_operations
        LOGGER.info("Oracle tag save starting | chunk_id=%s", response.chunk_id)
        with self._pool.acquire() as connection:
            try:
                with connection.cursor() as cursor:
                    for operation in operations:
                        self._execute_operation(cursor, operation, rows_by_source)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        LOGGER.info("Oracle tag save completed | chunk_id=%s", response.chunk_id)

    def save_batch_log(
        self, batch_id: str, started_at: datetime, finished_at: datetime, summary: dict[str, Any]
    ) -> None:
        row = {
            "batch_id": batch_id,
            "started_at": started_at,
            "finished_at": finished_at,
            "summary_json": json.dumps(summary, ensure_ascii=False),
            **summary,
        }
        rows_by_source = {"batch_summary": [row]}
        operations = self.pipeline.output.batch_operations
        if not operations:
            return
        LOGGER.info("Oracle batch summary save starting | batch_id=%s", batch_id)
        with self._pool.acquire() as connection:
            try:
                with connection.cursor() as cursor:
                    for operation in operations:
                        self._execute_operation(cursor, operation, rows_by_source)
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        LOGGER.info("Oracle batch summary save completed | batch_id=%s", batch_id)

    def _execute_operation(
        self,
        cursor: Any,
        operation: OutputOperation,
        rows_by_source: dict[str, list[dict[str, Any]]],
    ) -> None:
        sql = self.pipeline.read_dml_sql(operation.sql_file)
        source_rows = rows_by_source.get(operation.row_source, [])
        if not source_rows:
            return
        rows = [_merge_and_bind(sql, row, operation.binds) for row in source_rows]
        if operation.row_source in {
            "bq_details",
            "target_keywords",
            "bq_candidates",
            "llm_calls",
        }:
            cursor.executemany(sql, rows)
        else:
            cursor.execute(sql, **rows[0])

    def close(self) -> None:
        self._pool.close()


def _tag_rows(
    response: TagResponse, *, batch_id: str = ""
) -> dict[str, list[dict[str, Any]]]:
    detail_payload = [item.model_dump(mode="json") for item in response.bq_tag_details]
    response_row = {
        "batch_id": batch_id,
        "chunk_id": response.chunk_id,
        "status": str(response.tagging_status),
        "bqdomain_keys_csv": ",".join(response.bqdomain_keys),
        "bqdomain_keys_json": json.dumps(response.bqdomain_keys, ensure_ascii=False),
        "lv1_bqdomain_keys_csv": ",".join(response.lv1_bqdomain_keys),
        "lv1_bqdomain_keys_json": json.dumps(response.lv1_bqdomain_keys, ensure_ascii=False),
        "target_keywords_json": json.dumps(response.target_keywords, ensure_ascii=False),
        "bq_tag_details_json": json.dumps(detail_payload, ensure_ascii=False),
        "bq_count": len(response.bqdomain_keys),
        "keyword_count": len(response.target_keywords),
        "llm_call_count": response.llm_call_count,
        "tagged_at": response.tagged_at,
        "error": response.error,
        "llm_latency_ms": response.llm_latency_ms,
        "retry_count": response.retry_count,
    }
    detail_rows = [
        {
            "batch_id": batch_id,
            "chunk_id": response.chunk_id,
            "bq_key": detail.bqdomain_key,
            "bq_name": detail.bqdomain_nm,
            "leaf_name": detail.leaf_entity_nm,
            "relevance_score": detail.relevance_score,
            "lv1_key": detail.lv1_bqdomain_key,
            "lv1_name": detail.lv1_bqdomain_nm,
            "target_keywords_json": json.dumps(
                [item.model_dump() for item in detail.target_keywords], ensure_ascii=False
            ),
        }
        for detail in response.bq_tag_details
    ]
    keyword_rows = [
        {
            "batch_id": batch_id,
            "chunk_id": response.chunk_id,
            "bq_key": detail.bqdomain_key,
            "seqno": keyword.seqno,
            "keyword_name": keyword.name,
        }
        for detail in response.bq_tag_details
        for keyword in detail.target_keywords
    ]
    candidate_rows = [
        {
            "batch_id": batch_id,
            "chunk_id": response.chunk_id,
            "bq_key": candidate.bqdomain_key,
            "bq_name": candidate.bqdomain_nm,
            "name_path": candidate.name_path,
            "rank_no": candidate.rank_no,
            "select_score": candidate.select_score,
            "confirm_score": candidate.confirm_score,
            "accepted_yn": "Y" if candidate.accepted else "N",
            "reject_reason": candidate.reject_reason,
            "evidence_json": json.dumps(candidate.evidence, ensure_ascii=False),
            "rationale": candidate.rationale,
            "evidence_verified_yn": "Y" if candidate.evidence_verified else "N",
        }
        for candidate in response.bq_candidates
    ]
    llm_call_rows = [
        {
            "batch_id": batch_id,
            "chunk_id": response.chunk_id,
            **item.model_dump(),
            "latency_ms": _round_midpoint_toward_zero(item.latency_ms),
        }
        for item in response.llm_call_logs
    ]
    return {
        "response": [response_row],
        "bq_details": detail_rows,
        "target_keywords": keyword_rows,
        "bq_candidates": candidate_rows,
        "llm_calls": llm_call_rows,
    }


def _row_dict(cursor: Any, row: Any) -> dict[str, Any]:
    columns = [str(item[0]).upper() for item in cursor.description]
    return dict(zip(columns, row, strict=True))


def _round_midpoint_toward_zero(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_DOWN))


def _mapped(row: dict[str, Any], result_column: str | None, required: bool = False) -> Any:
    if result_column is None:
        return None
    key = result_column.upper()
    if key not in row:
        if required:
            raise ValueError(f"configured result column not returned by SELECT: {result_column}")
        return None
    return row[key]


def _optional_text(
    row: dict[str, Any], result_column: str | None, required: bool = False
) -> str | None:
    value = _mapped(row, result_column, required=required)
    if value is None:
        return None
    reader = getattr(value, "read", None)
    if callable(reader):
        value = reader()
    return str(value)


def _text_list(value: Any) -> tuple[str, ...]:
    reader = getattr(value, "read", None)
    if callable(reader):
        value = reader()
    if value is None or value == "":
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return (value,)
        if isinstance(parsed, list):
            return tuple(str(item) for item in parsed)
    return (str(value),)


def _bind_values(sql: str, values: dict[str, Any]) -> dict[str, Any]:
    required = bind_names(sql)
    missing = sorted(required - values.keys())
    if missing:
        raise ValueError("missing SQL bind values: " + ", ".join(missing))
    return {name: values[name] for name in required}


def _merge_and_bind(
    sql: str, row: dict[str, Any], static_binds: dict[str, Any]
) -> dict[str, Any]:
    duplicates = row.keys() & static_binds.keys()
    if duplicates:
        raise ValueError("output static binds conflict with row fields: " + ", ".join(duplicates))
    return _bind_values(sql, {**row, **static_binds})
