"""Oracle adapter driven entirely by the external schema mapping."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from .config import Settings
from .models import BQDomain, TagResponse, TargetKeyword
from .schema_config import SchemaMapping


class OracleRepository:
    def __init__(
        self,
        settings: Settings,
        schema: SchemaMapping | None = None,
        pool: Any | None = None,
    ):
        self.settings = settings
        self.schema = schema or SchemaMapping.load(settings.schema_config_path)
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

    def load_bq_domains(self) -> list[BQDomain]:
        oracle = self.schema.oracle
        domain_columns = oracle.columns.bq_domain
        optional_columns = [
            ("business_query", domain_columns.business_query),
            ("description", domain_columns.description),
            ("include_criteria", domain_columns.include_criteria),
            ("exclude_criteria", domain_columns.exclude_criteria),
        ]
        selected_optional = [(name, column) for name, column in optional_columns if column]
        domain_select = [
            f"d.{domain_columns.key}",
            f"d.{domain_columns.parent_key}",
            f"d.{domain_columns.name}",
            *(f"d.{column}" for _, column in selected_optional),
        ]
        active_filter = (
            f" WHERE d.{domain_columns.active} = :active" if domain_columns.active else ""
        )
        domain_sql = f"""
            SELECT {', '.join(domain_select)}
              FROM {oracle.table('bq_domain')} d
             {active_filter}
             ORDER BY d.{domain_columns.key}
        """

        map_columns = oracle.columns.keyword_map
        keyword_columns = oracle.columns.keyword
        deleted_filter = (
            f" WHERE k.{keyword_columns.deleted} = :not_deleted"
            if keyword_columns.deleted
            else ""
        )
        keyword_sql = f"""
            SELECT m.{map_columns.bq_key}, k.{keyword_columns.seqno}, k.{keyword_columns.name}
              FROM {oracle.table('bq_keyword_map')} m
              JOIN {oracle.table('bq_keyword')} k
                ON k.{keyword_columns.seqno} = m.{map_columns.keyword_seqno}
             {deleted_filter}
             ORDER BY m.{map_columns.bq_key}, k.{keyword_columns.seqno}
        """

        domain_data: dict[str, dict[str, Any]] = {}
        with self._pool.acquire() as connection:
            with connection.cursor() as cursor:
                domain_params = (
                    {"active": oracle.values.active} if domain_columns.active else {}
                )
                cursor.execute(domain_sql, **domain_params)
                logical_fields = [
                    "key",
                    "parent_key",
                    "name",
                    *(name for name, _ in selected_optional),
                ]
                for row in cursor:
                    values = dict(zip(logical_fields, row, strict=True))
                    key = str(values["key"])
                    if key in domain_data:
                        raise ValueError(f"duplicate BQ Domain Key from Oracle: {key}")
                    domain_data[key] = {
                        "parent_key": (
                            str(values["parent_key"])
                            if values["parent_key"] is not None
                            else None
                        ),
                        "name": str(values["name"]),
                        "business_query": _text(values.get("business_query")),
                        "description": _text(values.get("description")),
                        "include_criteria": _text_list(values.get("include_criteria")),
                        "exclude_criteria": _text_list(values.get("exclude_criteria")),
                        "keywords": {},
                    }

                keyword_params = (
                    {"not_deleted": oracle.values.not_deleted}
                    if keyword_columns.deleted
                    else {}
                )
                cursor.execute(keyword_sql, **keyword_params)
                for key, seqno, keyword_name in cursor:
                    current = domain_data.get(str(key))
                    if current is not None and seqno is not None and keyword_name is not None:
                        identity = (int(seqno), str(keyword_name))
                        current["keywords"][identity] = TargetKeyword(
                            seqno=identity[0], name=identity[1]
                        )

        return [
            BQDomain(
                key=key,
                parent_key=value["parent_key"],
                name=value["name"],
                keywords=tuple(value["keywords"].values()),
                business_query=value["business_query"],
                description=value["description"],
                include_criteria=value["include_criteria"],
                exclude_criteria=value["exclude_criteria"],
            )
            for key, value in domain_data.items()
        ]

    def save_tag_response(self, response: TagResponse) -> None:
        oracle = self.schema.oracle
        summary = oracle.columns.tag_summary
        detail = oracle.columns.bq_tag
        keyword = oracle.columns.target_keyword

        delete_keywords = (
            f"DELETE FROM {oracle.table('target_keyword')} "
            f"WHERE {keyword.chunk_id} = :chunk_id"
        )
        delete_details = (
            f"DELETE FROM {oracle.table('bq_tag')} "
            f"WHERE {detail.chunk_id} = :chunk_id"
        )
        insert_detail = f"""
            INSERT INTO {oracle.table('bq_tag')}
                ({detail.chunk_id}, {detail.bq_key}, {detail.bq_name}, {detail.leaf_name},
                 {detail.relevance_score}, {detail.lv1_key}, {detail.lv1_name})
            VALUES (:chunk_id, :bq_key, :bq_name, :leaf_name, :relevance,
                    :lv1_key, :lv1_name)
        """
        insert_keyword = f"""
            INSERT INTO {oracle.table('target_keyword')}
                ({keyword.chunk_id}, {keyword.bq_key}, {keyword.seqno}, {keyword.name})
            VALUES (:chunk_id, :bq_key, :seqno, :keyword_name)
        """
        merge_summary = f"""
            MERGE INTO {oracle.table('tag_summary')} target
            USING (SELECT :chunk_id AS {summary.chunk_id} FROM dual) source
               ON (target.{summary.chunk_id} = source.{summary.chunk_id})
            WHEN MATCHED THEN UPDATE SET
                 target.{summary.status} = :status,
                 target.{summary.llm_call_count} = :llm_calls,
                 target.{summary.tagged_at} = :tagged_at,
                 target.{summary.error} = :error
            WHEN NOT MATCHED THEN INSERT
                ({summary.chunk_id}, {summary.status}, {summary.llm_call_count},
                 {summary.tagged_at}, {summary.error})
            VALUES (:chunk_id, :status, :llm_calls, :tagged_at, :error)
        """
        detail_rows = [
            {
                "chunk_id": response.chunk_id,
                "bq_key": item.bqdomain_key,
                "bq_name": item.bqdomain_nm,
                "leaf_name": item.leaf_entity_nm,
                "relevance": item.relevance_score,
                "lv1_key": item.lv1_bqdomain_key,
                "lv1_name": item.lv1_bqdomain_nm,
            }
            for item in response.bq_tag_details
        ]
        keyword_rows = [
            {
                "chunk_id": response.chunk_id,
                "bq_key": item.bqdomain_key,
                "seqno": selected.seqno,
                "keyword_name": selected.name,
            }
            for item in response.bq_tag_details
            for selected in item.target_keywords
        ]
        with self._pool.acquire() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(delete_keywords, chunk_id=response.chunk_id)
                    cursor.execute(delete_details, chunk_id=response.chunk_id)
                    if detail_rows:
                        cursor.executemany(insert_detail, detail_rows)
                    if keyword_rows:
                        cursor.executemany(insert_keyword, keyword_rows)
                    cursor.execute(
                        merge_summary,
                        chunk_id=response.chunk_id,
                        status=str(response.tagging_status),
                        llm_calls=response.llm_call_count,
                        tagged_at=response.tagged_at,
                        error=response.error,
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def save_batch_log(
        self, batch_id: str, started_at: datetime, finished_at: datetime, summary: dict[str, Any]
    ) -> None:
        oracle = self.schema.oracle
        columns = oracle.columns.batch_log
        sql = f"""
            INSERT INTO {oracle.table('batch_log')}
                ({columns.batch_id}, {columns.started_at},
                 {columns.finished_at}, {columns.summary_json})
            VALUES (:batch_id, :started_at, :finished_at, :summary_json)
        """
        with self._pool.acquire() as connection:
            try:
                with connection.cursor() as cursor:
                    cursor.execute(
                        sql,
                        batch_id=batch_id,
                        started_at=started_at,
                        finished_at=finished_at,
                        summary_json=json.dumps(summary, ensure_ascii=False),
                    )
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def close(self) -> None:
        self._pool.close()


def _text(value: Any) -> str:
    reader = getattr(value, "read", None)
    if callable(reader):
        value = reader()
    return "" if value is None else str(value)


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
