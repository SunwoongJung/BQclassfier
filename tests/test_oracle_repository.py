from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bq_tagging.config import Settings
from bq_tagging.models import BQTagDetail, KeywordSelection, TagResponse, TaggingStatus
from bq_tagging.oracle_repository import OracleRepository
from bq_tagging.pipeline_config import PipelineConfig


BQ_COLUMNS = [
    "BQ_KEY",
    "PARENT_BQ_KEY",
    "BQ_NAME",
    "BUSINESS_QUERY",
    "BQ_DESCRIPTION",
    "INCLUDE_CRITERIA",
    "EXCLUDE_CRITERIA",
    "KEYWORD_SEQNO",
    "KEYWORD_NAME",
]


class FakeCursor:
    def __init__(self, bq_rows=None, chunk_rows=None):
        self.bq_rows = bq_rows or []
        self.chunk_rows = chunk_rows or []
        self.rows = []
        self.description = []
        self.arraysize = None
        self.executed: list[tuple[str, dict]] = []
        self.executed_many: list[tuple[str, list[dict]]] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, **params):
        self.executed.append((sql, params))
        normalized = " ".join(sql.split()).upper()
        if "FROM PRTL_BQDOMAIN D" in normalized:
            self.rows = self.bq_rows
            self.description = [(name,) for name in BQ_COLUMNS]
        elif "FROM MIP_CHUNK_SOURCE C" in normalized:
            self.rows = self.chunk_rows
            self.description = [
                (name,)
                for name in (
                    "CHUNK_ID",
                    "CHUNK_TEXT",
                    "DOCUMENT_ID",
                    "TITLE",
                    "SOURCE_NAME",
                    "PUBLISHED_AT",
                )
            ]
        else:
            self.rows = []
            self.description = []

    def executemany(self, sql, rows):
        self.executed_many.append((sql, list(rows)))

    def __iter__(self):
        return iter(self.rows)


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0
        self.rollbacks = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1


class FakePool:
    def __init__(self, cursor):
        self.connection = FakeConnection(cursor)

    def acquire(self):
        return self.connection


def bq_row(key, parent, name, seqno=None, keyword=None, query=""):
    return (key, parent, name, query, "description", '["include"]', '["exclude"]', seqno, keyword)


def tag_response() -> TagResponse:
    return TagResponse(
        chunk_id="C1",
        tagging_status=TaggingStatus.TAGGED,
        bqdomain_keys=["L"],
        lv1_bqdomain_keys=["R"],
        target_keywords=["Yield"],
        bq_tag_details=[
            BQTagDetail(
                bqdomain_key="L",
                bqdomain_nm="Leaf",
                leaf_entity_nm="Leaf",
                relevance_score=0.9,
                lv1_bqdomain_key="R",
                lv1_bqdomain_nm="Root",
                target_keywords=[KeywordSelection(seqno=10, name="Yield")],
            )
        ],
    )


class OracleRepositoryTests(unittest.TestCase):
    def test_loads_bq_from_external_select_mapping(self) -> None:
        cursor = FakeCursor(
            bq_rows=[
                bq_row("R", None, "Root"),
                bq_row("L", "R", "Leaf", 10, "Yield", "What affects yield?"),
            ]
        )
        domains = OracleRepository(Settings(), pool=FakePool(cursor)).load_bq_domains()
        by_key = {domain.key: domain for domain in domains}
        self.assertEqual(by_key["L"].keywords[0].name, "Yield")
        self.assertEqual(by_key["L"].business_query, "What affects yield?")
        select_sql = cursor.executed[0][0]
        self.assertIn("SELECT d.BQDOMAIN_KEY AS BQ_KEY", select_sql)
        self.assertEqual(cursor.executed[0][1], {"active": "Y", "not_deleted": "N"})

    def test_repeated_bq_rows_must_be_consistent(self) -> None:
        cursor = FakeCursor(
            bq_rows=[bq_row("R", None, "Root"), bq_row("R", None, "Different")]
        )
        repository = OracleRepository(Settings(), pool=FakePool(cursor))
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            repository.load_bq_domains()

    def test_save_runs_external_dml_in_one_transaction(self) -> None:
        cursor = FakeCursor()
        pool = FakePool(cursor)
        repository = OracleRepository(Settings(), pool=pool)
        repository.save_tag_response(tag_response())
        sql_text = " ".join(sql for sql, _ in cursor.executed).upper()
        self.assertIn("DELETE FROM MIP_CHUNK_TARGET_KEYWORD", sql_text)
        self.assertIn("DELETE FROM MIP_CHUNK_BQ_TAG", sql_text)
        self.assertIn("MERGE INTO MIP_CHUNK_TAG_SUMMARY", sql_text)
        self.assertEqual(pool.connection.commits, 1)
        self.assertEqual(pool.connection.rollbacks, 0)
        self.assertEqual(len(cursor.executed_many), 2)

    def test_output_operation_can_be_replaced_with_update(self) -> None:
        data = json.loads(Path("pipeline.example.json").read_text(encoding="utf-8"))
        data["output"] = {
            "type": "oracle_sql",
            "chunk_operations": [
                {"name": "custom_update", "sql_file": "update.sql", "row_source": "response"}
            ],
            "batch_operations": [],
        }
        data["sources"]["bq"]["sql_file"] = "select.sql"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pipeline.json").write_text(json.dumps(data), encoding="utf-8")
            (root / "update.sql").write_text(
                "UPDATE CUSTOM_RESULT SET STATE = :status WHERE ITEM_ID = :chunk_id",
                encoding="utf-8",
            )
            (root / "select.sql").write_text(
                "SELECT 1 AS BQ_KEY FROM dual", encoding="utf-8"
            )
            pipeline = PipelineConfig.load(root / "pipeline.json")
            cursor = FakeCursor()
            repository = OracleRepository(Settings(), pipeline=pipeline, pool=FakePool(cursor))
            repository.save_tag_response(
                TagResponse(chunk_id="C1", tagging_status=TaggingStatus.UNTAGGED)
            )
        self.assertIn("UPDATE CUSTOM_RESULT", cursor.executed[0][0])
        self.assertEqual(cursor.executed[0][1], {"chunk_id": "C1", "status": "UNTAGGED"})

    def test_oracle_chunk_select_uses_external_query_and_mapping(self) -> None:
        pipeline = PipelineConfig.load("pipeline.oracle-chunks.example.json")
        cursor = FakeCursor(
            chunk_rows=[("C1", "raw text", "D1", "title", "news", None)]
        )
        repository = OracleRepository(Settings(), pipeline=pipeline, pool=FakePool(cursor))
        chunks = list(repository.iter_chunks(limit=1, chunk_id="C1"))
        self.assertEqual(chunks[0].text, "raw text")
        self.assertEqual(chunks[0].metadata["source"], "news")
        self.assertEqual(cursor.executed[0][1], {"chunk_id": "C1", "limit": 1})


if __name__ == "__main__":
    unittest.main()
