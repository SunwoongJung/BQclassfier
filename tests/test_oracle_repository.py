from __future__ import annotations

import unittest
import json
from pathlib import Path

from bq_tagging.config import Settings
from bq_tagging.models import (
    BQTagDetail,
    KeywordSelection,
    TagResponse,
    TaggingStatus,
)
from bq_tagging.oracle_repository import OracleRepository
from bq_tagging.schema_config import SchemaMapping


class FakeCursor:
    def __init__(self, domain_rows=None, keyword_rows=None):
        self.domain_rows = domain_rows or []
        self.keyword_rows = keyword_rows or []
        self.rows = []
        self.executed: list[tuple[str, dict]] = []
        self.executed_many: list[tuple[str, list[dict]]] = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, **params):
        self.executed.append((sql, params))
        normalized = " ".join(sql.split())
        if normalized.startswith("SELECT d."):
            self.rows = self.domain_rows
        elif normalized.startswith("SELECT m."):
            self.rows = self.keyword_rows
        else:
            self.rows = []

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


class OracleRepositoryTests(unittest.TestCase):
    def test_loads_domains_and_allowed_keywords(self) -> None:
        cursor = FakeCursor(
            domain_rows=[("R", None, "Root"), ("L", "R", "Leaf")],
            keyword_rows=[("L", 10, "Yield"), ("INACTIVE", 20, "Ignored")],
        )
        domains = OracleRepository(Settings(), pool=FakePool(cursor)).load_bq_domains()
        by_key = {domain.key: domain for domain in domains}
        self.assertEqual(by_key["L"].keywords[0].name, "Yield")
        self.assertEqual(by_key["R"].keywords, ())

    def test_detects_duplicate_source_domain_key(self) -> None:
        cursor = FakeCursor(domain_rows=[("R", None, "Root"), ("R", None, "Root")])
        repository = OracleRepository(Settings(), pool=FakePool(cursor))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            repository.load_bq_domains()

    def test_save_is_transactional_idempotent_dml_without_ddl(self) -> None:
        cursor = FakeCursor()
        pool = FakePool(cursor)
        repository = OracleRepository(Settings(), pool=pool)
        response = TagResponse(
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
        repository.save_tag_response(response)
        sql_text = " ".join(sql for sql, _ in cursor.executed).upper()
        self.assertIn("DELETE FROM MIP_CHUNK_TARGET_KEYWORD", sql_text)
        self.assertIn("DELETE FROM MIP_CHUNK_BQ_TAG", sql_text)
        self.assertIn("MERGE INTO MIP_CHUNK_TAG_SUMMARY", sql_text)
        self.assertFalse(any(word in sql_text for word in ("CREATE ", "ALTER ", "DROP ")))
        self.assertEqual(pool.connection.commits, 1)
        self.assertEqual(pool.connection.rollbacks, 0)
        self.assertEqual(len(cursor.executed_many), 2)

    def test_custom_schema_and_table_mapping_is_used_in_sql(self) -> None:
        data = json.loads(Path("schema.example.json").read_text(encoding="utf-8"))
        data["oracle"]["schema_name"] = "OWNER_A"
        data["oracle"]["tables"]["tag_summary"] = "CUSTOM_SUMMARY"
        data["oracle"]["columns"]["tag_summary"]["chunk_id"] = "ITEM_ID"
        schema = SchemaMapping.model_validate(data)
        cursor = FakeCursor()
        repository = OracleRepository(Settings(), schema=schema, pool=FakePool(cursor))
        repository.save_tag_response(
            TagResponse(chunk_id="C1", tagging_status=TaggingStatus.UNTAGGED)
        )
        sql_text = " ".join(sql for sql, _ in cursor.executed).upper()
        self.assertIn("MERGE INTO OWNER_A.CUSTOM_SUMMARY", sql_text)
        self.assertIn("ITEM_ID", sql_text)


if __name__ == "__main__":
    unittest.main()
