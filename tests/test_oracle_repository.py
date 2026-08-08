from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bq_tagging.config import Settings
from bq_tagging.models import (
    BQCandidate,
    BQTagDetail,
    KeywordSelection,
    LLMCallLog,
    TagResponse,
    TaggingStatus,
)
from bq_tagging.oracle_repository import OracleRepository, _round_midpoint_toward_zero
from bq_tagging.pipeline_config import PipelineConfig


BQ_COLUMNS = [
    "BQ_KEY",
    "BQ_NAME",
    "BQ_LEAF_NM",
    "BQ_LV1_KEY",
    "BQ_LV1_NM",
    "BQ_NAME_PATH",
    "BQ_ADD_INFO",
    "BQ_CATEGORY",
]

# select_bq_with_keywords.sql returns the same rows plus the keyword pair.
BQ_KEYWORD_COLUMNS = [*BQ_COLUMNS, "KEYWORD_SEQNO", "KEYWORD_NAME"]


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
        if "FROM VUI_BQDOMAIN_HGIERARCHY H" in normalized:
            self.rows = self.bq_rows
            columns = (
                BQ_KEYWORD_COLUMNS
                if "KEYWORD_SEQNO" in normalized
                else BQ_COLUMNS
            )
            self.description = [(name,) for name in columns]
        elif "FROM ING_DOCUMENT_CHUNKS C" in normalized:
            self.rows = self.chunk_rows
            self.description = [
                (name,)
                for name in (
                    "CHUNK_ID",
                    "DOC_ID",
                    "SOURCE_TYPE",
                    "CHUNK_TEXT",
                )
            ]
        else:
            self.rows = []
            self.description = []

    def executemany(self, sql, rows):
        self.executed_many.append((sql, list(rows)))

    def __iter__(self):
        return iter(self.rows)


class FakeLob:
    def __init__(self, value: str):
        self.value = value

    def read(self):
        return self.value


class FakeConnection:
    def __init__(self, cursor):
        self._cursor = cursor
        self.commits = 0
        self.rollbacks = 0
        self.pings = 0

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

    def ping(self):
        self.pings += 1


class FakePool:
    def __init__(self, cursor):
        self.connection = FakeConnection(cursor)

    def acquire(self):
        return self.connection


def bq_row(key, name, leaf_nm=None, lv1_key=None, lv1_nm=None, path=None,
           add_info=None, category=None):
    return (key, name, leaf_nm, lv1_key, lv1_nm, path, add_info, category)


def bq_keyword_row(key, name, leaf_nm=None, lv1_key=None, lv1_nm=None, path=None,
                   add_info=None, category=None, seqno=None, keyword=None):
    return (key, name, leaf_nm, lv1_key, lv1_nm, path, add_info, category, seqno, keyword)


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
        bq_candidates=[
            BQCandidate(
                bqdomain_key="L",
                bqdomain_nm="Leaf",
                name_path="Root > Leaf",
                rank_no=1,
                select_score=0.88,
                confirm_score=0.9,
                accepted=True,
            ),
            BQCandidate(
                bqdomain_key="X",
                bqdomain_nm="Other",
                name_path="Root > Other",
                rank_no=2,
                select_score=0.71,
                confirm_score=0.2,
                accepted=False,
                reject_reason="BELOW_THRESHOLD",
            ),
        ],
        llm_call_logs=[
            LLMCallLog(
                node_bqdomain_key="L",
                node_depth=2,
                node_type="LEAF",
                llm_model="model",
                prompt_tokens=10,
                completion_tokens=5,
                latency_ms=12.5,
                result_status="TAGGED",
                relevance_score=0.9,
            )
        ],
    )


class OracleRepositoryTests(unittest.TestCase):
    def test_connection_pings_acquired_connection(self) -> None:
        pool = FakePool(FakeCursor())
        latency_ms = OracleRepository(Settings(), pool=pool).test_connection()
        self.assertEqual(pool.connection.pings, 1)
        self.assertGreaterEqual(latency_ms, 0.0)

    def test_latency_rounds_to_nearest_with_midpoint_toward_zero(self) -> None:
        self.assertEqual(_round_midpoint_toward_zero(12.4), 12)
        self.assertEqual(_round_midpoint_toward_zero(12.5), 12)
        self.assertEqual(_round_midpoint_toward_zero(12.6), 13)

    def test_loads_flattened_leaf_paths_from_external_select(self) -> None:
        cursor = FakeCursor(
            bq_rows=[
                bq_row(
                    "C07",
                    "memory solution",
                    "memory solution",
                    "C",
                    "제품",
                    "제품 > memory solution",
                    "메모리 사업",
                    "제품-라인",
                ),
            ]
        )
        leaves = OracleRepository(Settings(), pool=FakePool(cursor)).load_bq_leaves()
        leaf = leaves[0]
        # 조상 정보는 부모 체인 없이 뷰 컬럼에서 그대로 온다.
        self.assertEqual(leaf.lv1_key, "C")
        self.assertEqual(leaf.lv1_name, "제품")
        self.assertEqual(leaf.name_path, "제품 > memory solution")
        self.assertEqual(leaf.leaf_entity_nm, "memory solution")
        self.assertEqual(leaf.description, "메모리 사업")
        self.assertEqual(leaf.business_query, "제품-라인")
        select_sql = cursor.executed[0][0]
        self.assertIn("FROM VUI_BQDOMAIN_HGIERARCHY", select_sql)
        self.assertEqual(cursor.executed[0][1], {})

    def test_missing_optional_columns_become_empty_strings(self) -> None:
        cursor = FakeCursor(bq_rows=[bq_row("C07", "memory solution")])
        leaves = OracleRepository(Settings(), pool=FakePool(cursor)).load_bq_leaves()
        self.assertEqual(leaves[0].description, "")
        self.assertEqual(leaves[0].business_query, "")
        self.assertEqual(leaves[0].lv1_key, "")
        # path_text 는 NAME_PATH 가 비면 이름으로 대체된다.
        self.assertEqual(leaves[0].path_text, "memory solution")

    def test_keyword_select_folds_repeated_rows_into_one_leaf(self) -> None:
        pipeline = PipelineConfig.load("pipeline.test.json")
        pipeline.sources.bq.sql_file = "sql/select_bq_with_keywords.sql"
        pipeline.sources.bq.binds = {"not_deleted": "N"}
        pipeline.sources.bq.columns.keyword_seqno = "KEYWORD_SEQNO"
        pipeline.sources.bq.columns.keyword_name = "KEYWORD_NAME"
        cursor = FakeCursor(
            bq_rows=[
                bq_keyword_row("C07", "memory solution", seqno=10, keyword="Yield"),
                bq_keyword_row("C07", "memory solution", seqno=11, keyword="DRAM"),
            ]
        )
        leaves = OracleRepository(
            Settings(), pipeline, pool=FakePool(cursor)
        ).load_bq_leaves()
        self.assertEqual(len(leaves), 1)
        self.assertEqual([keyword.name for keyword in leaves[0].keywords], ["Yield", "DRAM"])
        self.assertEqual(cursor.executed[0][1], {"not_deleted": "N"})

    def test_repeated_bq_rows_must_be_consistent(self) -> None:
        cursor = FakeCursor(
            bq_rows=[bq_row("R", "Root"), bq_row("R", "Different")]
        )
        repository = OracleRepository(Settings(), pool=FakePool(cursor))
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            repository.load_bq_leaves()

    def test_save_runs_external_dml_in_one_transaction(self) -> None:
        cursor = FakeCursor()
        pool = FakePool(cursor)
        repository = OracleRepository(Settings(), pool=pool)
        repository.save_tag_response(tag_response(), batch_id="B1")
        sql_text = " ".join(sql for sql, _ in cursor.executed).upper()
        self.assertIn("DELETE FROM MIP_CHUNK_TARGET_KEYWORD", sql_text)
        self.assertIn("DELETE FROM MIP_CHUNK_BQ_TAG", sql_text)
        self.assertIn("DELETE FROM MIP_CHUNK_BQ_CANDIDATE", sql_text)
        self.assertIn("INSERT INTO MIP_CHUNK_TAG_SUMMARY", sql_text)
        self.assertEqual(pool.connection.commits, 1)
        self.assertEqual(pool.connection.rollbacks, 0)
        self.assertEqual(len(cursor.executed_many), 4)
        log_sql, log_rows = cursor.executed_many[-1]
        self.assertIn("INSERT INTO MIP_BQ_TAGGING_LOG", log_sql)
        self.assertEqual(log_rows[0]["batch_id"], "B1")
        self.assertEqual(log_rows[0]["latency_ms"], 12)

    def test_every_result_row_carries_the_batch_id(self) -> None:
        # 배치 스냅샷이므로 모든 결과 행이 자기 배치를 알고 있어야 한다.
        cursor = FakeCursor()
        repository = OracleRepository(Settings(), pool=FakePool(cursor))
        repository.save_tag_response(tag_response(), batch_id="B1")
        for sql, rows in cursor.executed_many:
            self.assertEqual(rows[0]["batch_id"], "B1", sql)
        for sql, binds in cursor.executed:
            if "DELETE" in sql.upper() or "INSERT INTO MIP_CHUNK_TAG_SUMMARY" in sql.upper():
                self.assertEqual(binds["batch_id"], "B1", sql)

    def test_rejected_candidates_are_persisted(self) -> None:
        cursor = FakeCursor()
        repository = OracleRepository(Settings(), pool=FakePool(cursor))
        repository.save_tag_response(tag_response(), batch_id="B1")
        candidate_sql, rows = next(
            (sql, rows)
            for sql, rows in cursor.executed_many
            if "MIP_CHUNK_BQ_CANDIDATE" in sql
        )
        by_key = {row["bq_key"]: row for row in rows}
        self.assertEqual(by_key["L"]["accepted_yn"], "Y")
        self.assertIsNone(by_key["L"]["reject_reason"])
        # 탈락 후보도 사유와 함께 남는다.
        self.assertEqual(by_key["X"]["accepted_yn"], "N")
        self.assertEqual(by_key["X"]["reject_reason"], "BELOW_THRESHOLD")
        self.assertEqual(by_key["X"]["confirm_score"], 0.2)
        self.assertEqual(by_key["X"]["rank_no"], 2)

    def test_output_operation_can_be_replaced_with_update(self) -> None:
        data = json.loads(
            Path("pipeline.milvus.example.json").read_text(encoding="utf-8")
        )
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
            chunk_rows=[("C1", "D1", "news", FakeLob("raw text"))]
        )
        repository = OracleRepository(Settings(), pipeline=pipeline, pool=FakePool(cursor))
        chunks = list(repository.iter_chunks(limit=1, chunk_id="C1"))
        self.assertEqual(chunks[0].text, "raw text")
        self.assertEqual(chunks[0].metadata["source_type"], "news")
        self.assertEqual(cursor.executed[0][1], {"chunk_id": "C1", "limit": 1})
        self.assertNotIn("MIP_CHUNK_TAG_SUMMARY", cursor.executed[0][0])


if __name__ == "__main__":
    unittest.main()
