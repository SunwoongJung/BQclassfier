from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from bq_tagging.bq_tree import build_bq_tree
from bq_tagging.local_data import iter_chunks_jsonl, load_bq_domains_json
from bq_tagging.pipeline_config import PipelineConfig, bind_names


class PipelineConfigTests(unittest.TestCase):
    def test_loads_external_select_and_dml(self) -> None:
        pipeline = PipelineConfig.load("pipeline.test.json")
        chunk_sql = pipeline.read_select_sql(pipeline.sources.chunks.sql_file)
        select_sql = pipeline.read_select_sql(pipeline.sources.bq.sql_file)
        dml_sql = pipeline.read_dml_sql(
            pipeline.output.chunk_operations[0].sql_file
        )
        self.assertIn("FROM ING_DOCUMENT_CHUNKS", chunk_sql)
        # The hierarchy view carries the tree; PRTL_BQDOMAIN only adds descriptions.
        self.assertIn("FROM VUI_BQDOMAIN_HGIERARCHY", select_sql)
        self.assertIn("LEFT JOIN PRTL_BQDOMAIN", select_sql)
        self.assertTrue(dml_sql.startswith("DELETE"))
        self.assertEqual(bind_names(select_sql), set())

    def test_leading_comments_are_accepted_in_input_sql(self) -> None:
        pipeline = PipelineConfig.load("pipeline.test.json")
        select_sql = pipeline.read_select_sql(pipeline.sources.bq.sql_file)
        self.assertTrue(select_sql.startswith("--"))
        self.assertIn("SELECT h.BQDOMAIN_KEY", select_sql)

    def test_rejects_ddl_and_multiple_statements(self) -> None:
        data = json.loads(
            Path("pipeline.milvus.example.json").read_text(encoding="utf-8")
        )
        data["sources"]["bq"]["sql_file"] = "select.sql"
        data["output"]["chunk_operations"] = [
            {"name": "bad", "sql_file": "bad.sql", "row_source": "response"}
        ]
        data["output"]["batch_operations"] = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config_path = root / "pipeline.json"
            config_path.write_text(json.dumps(data), encoding="utf-8")
            (root / "select.sql").write_text("SELECT 1 AS BQ_KEY FROM dual", encoding="utf-8")
            (root / "bad.sql").write_text("CREATE TABLE X (ID NUMBER)", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "output SQL"):
                PipelineConfig.load(config_path)
            (root / "bad.sql").write_text(
                "SELECT 1 FROM dual; DELETE FROM X", encoding="utf-8"
            )
            with self.assertRaisesRegex(ValueError, "one statement"):
                PipelineConfig.load(config_path)

    def test_rejects_unsafe_milvus_identifier(self) -> None:
        data = json.loads(
            Path("pipeline.milvus.example.json").read_text(encoding="utf-8")
        )
        data["sources"]["chunks"]["collection"] = "X; DROP TABLE Y"
        with self.assertRaises(ValidationError):
            PipelineConfig.model_validate(data)

    def test_sample_data_loads_into_canonical_models(self) -> None:
        chunks = list(iter_chunks_jsonl("sample_data/chunks.jsonl"))
        domains = load_bq_domains_json("sample_data/bq_taxonomy.json")
        tree = build_bq_tree(domains)
        self.assertEqual(len(chunks), 5)
        self.assertEqual(chunks[0].metadata["source"], "NEWS")
        self.assertEqual(tree.nodes["MKT_SUPPLY"].business_query[:3], "원재료")


if __name__ == "__main__":
    unittest.main()
