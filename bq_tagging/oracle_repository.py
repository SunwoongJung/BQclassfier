"""Oracle adapter: read chunks and the BQ hierarchy, write experiment results.

Physical table and column names stay in sql/ and the pipeline JSON, never here.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from .config import Settings
from .hierarchy import Hierarchy, build_hierarchy
from .models import Chunk, ChunkResult, RunSettings
from .pipeline_config import OracleChunkSource, PipelineConfig, bind_names


LOGGER = logging.getLogger(__name__)

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8").strip()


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
        LOGGER.info("Oracle 연결 확인 중")
        started = perf_counter()
        with self._pool.acquire() as connection:
            connection.ping()
        elapsed = (perf_counter() - started) * 1000
        LOGGER.info("Oracle 연결 정상 | latency_ms=%.1f", elapsed)
        return elapsed

    # ---------------------------------------------------------------- 입력

    def load_hierarchy(self) -> Hierarchy:
        """Read PRTL_BQDOMAIN and assemble the tree. Only NM is carried forward."""
        source = self.pipeline.sources.bq
        sql = self.pipeline.read_select_sql(source.sql_file)
        rows: list[tuple[str, str | None, str]] = []
        LOGGER.info("Oracle BQ query starting | sql_file=%s", source.sql_file)
        with self._pool.acquire() as connection:
            with connection.cursor() as cursor:
                cursor.execute(sql, **_bind_values(sql, source.binds))
                for raw_row in cursor:
                    row = _row_dict(cursor, raw_row)
                    rows.append(
                        (
                            str(_mapped(row, source.columns.key, required=True)),
                            _optional_text(row, source.columns.parent_key),
                            str(_mapped(row, source.columns.name, required=True)),
                        )
                    )
        LOGGER.info("Oracle BQ query completed | row_count=%s", len(rows))
        return build_hierarchy(
            rows,
            source_table=source.source_table,
            max_level=self.settings.max_hierarchy_depth,
        )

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
            with connection.cursor() as cursor:
                cursor.arraysize = self.settings.chunk_read_batch_size
                cursor.execute(sql, **_bind_values(sql, values))
                for raw_row in cursor:
                    row = _row_dict(cursor, raw_row)
                    current = str(_mapped(row, source.columns.chunk_id, required=True))
                    if chunk_id is not None and current != chunk_id:
                        continue
                    if limit is not None and emitted >= limit:
                        break
                    yield Chunk(
                        chunk_id=current,
                        text=_optional_text(row, source.columns.text, required=True) or "",
                        doc_id=_optional_text(row, source.columns.document_id),
                        metadata={
                            name: _mapped(row, column)
                            for name, column in source.columns.metadata.items()
                            if _mapped(row, column) is not None
                        },
                    )
                    emitted += 1
        LOGGER.info("Oracle chunk query completed | chunk_count=%s", emitted)

    # ---------------------------------------------------------------- 출력

    def start_run(
        self, run_id: str, run: RunSettings, hierarchy: Hierarchy, chunk_count: int
    ) -> None:
        row = {
            "run_id": run_id,
            "started_tm": datetime.now(),
            "direction": run.direction,
            "score_threshold": run.score_threshold,
            "top_n": run.top_n,
            "max_candidates_per_call": run.max_candidates_per_call,
            "llm_model": run.llm_model,
            "prompt_text": run.prompt_text,
            "hierarchy_generated_tm": _parse_iso(hierarchy.generated_at),
            "hierarchy_node_cnt": len(hierarchy.nodes),
            "hierarchy_max_lvl": hierarchy.max_level,
            "chunk_cnt": chunk_count,
            "status": "RUNNING",
        }
        LOGGER.info(
            "실행 기록 생성 | run=%s | direction=%s | 계층 노드=%s",
            run_id,
            run.direction,
            len(hierarchy.nodes),
        )
        self._execute(_sql("insert_run"), row)

    def finish_run(self, run_id: str, summary: dict[str, Any], status: str = "DONE") -> None:
        row = {
            "run_id": run_id,
            "finished_tm": datetime.now(),
            "chunk_cnt": summary.get("chunk_cnt", 0),
            "tagged_cnt": summary.get("tagged_cnt", 0),
            "untagged_cnt": summary.get("untagged_cnt", 0),
            "failed_cnt": summary.get("failed_cnt", 0),
            "total_llm_call_cnt": summary.get("total_llm_call_cnt", 0),
            "status": status,
            "err_msg": summary.get("err_msg"),
        }
        LOGGER.info("실행 기록 확정 | run=%s | status=%s", run_id, status)
        self._execute(_sql("update_run"), row)

    def save_chunk_result(self, run_id: str, result: ChunkResult) -> None:
        """One chunk's whole trace in a single transaction."""
        chunk_row = {
            "run_id": run_id,
            "chunk_id": result.chunk_id,
            "status": str(result.status),
            "final_keys": ",".join(result.final_keys)[:2000],
            "final_json": json.dumps(
                [node.model_dump(mode="json") for node in result.final],
                ensure_ascii=False,
            ),
            "llm_call_cnt": result.llm_call_count,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "elapsed_ms": int(result.elapsed_ms),
            "err_msg": (result.error or "")[:2000] or None,
        }
        level_rows = [
            {
                "run_id": run_id,
                "chunk_id": result.chunk_id,
                "step_no": step.step_no,
                "lvl": step.level,
                "batch_no": step.batch_no,
                "candidate_cnt": step.candidate_count,
                "returned_cnt": len(step.returned),
                "survived_cnt": len(step.survived_keys),
                "llm_model": step.llm_model,
                "prompt_tokens": step.prompt_tokens,
                "completion_tokens": step.completion_tokens,
                "latency_ms": int(step.latency_ms),
                "result_status": step.result_status,
                "err_msg": step.error_message,
            }
            for step in result.steps
        ]
        candidate_rows = [
            {
                "run_id": run_id,
                "chunk_id": result.chunk_id,
                "step_no": step.step_no,
                "lvl": node.level,
                "bqdomain_key": node.bqdomain_key,
                "bqdomain_nm": node.bqdomain_nm,
                "name_path": node.name_path[:2000],
                "score": node.relevance_score,
                "rank_no": node.rank_no,
                "survived_yn": "Y" if node.survived else "N",
                "is_final_yn": "Y" if node.is_final else "N",
                "rationale": node.rationale[:1000] or None,
            }
            for step in result.steps
            for node in step.returned
        ]
        with self._pool.acquire() as connection:
            try:
                with connection.cursor() as cursor:
                    sql = _sql("insert_run_chunk")
                    cursor.execute(sql, **_bind_values(sql, chunk_row))
                    if level_rows:
                        sql = _sql("insert_run_level")
                        cursor.executemany(
                            sql, [_bind_values(sql, row) for row in level_rows]
                        )
                    if candidate_rows:
                        sql = _sql("insert_run_candidate")
                        cursor.executemany(
                            sql, [_bind_values(sql, row) for row in candidate_rows]
                        )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def _execute(self, sql: str, row: dict[str, Any]) -> None:
        with self._pool.acquire() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(sql, **_bind_values(sql, row))
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def close(self) -> None:
        self._pool.close()


def _parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value).replace(tzinfo=None)
    except ValueError:
        return None


def _row_dict(cursor: Any, row: Any) -> dict[str, Any]:
    columns = [str(item[0]).upper() for item in cursor.description]
    return dict(zip(columns, row, strict=True))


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


def _bind_values(sql: str, values: dict[str, Any]) -> dict[str, Any]:
    required = bind_names(sql)
    missing = sorted(required - values.keys())
    if missing:
        raise ValueError("missing SQL bind values: " + ", ".join(missing))
    return {name: values[name] for name in required}
