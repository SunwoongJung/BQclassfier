from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from bq_tagging.bq_tree import build_bq_tree
from bq_tagging.local_data import iter_chunks_jsonl, load_bq_domains_json
from bq_tagging.schema_config import SchemaMapping


class SchemaConfigTests(unittest.TestCase):
    def test_loads_example_and_qualifies_oracle_schema(self) -> None:
        data = json.loads(Path("schema.example.json").read_text(encoding="utf-8"))
        data["oracle"]["schema_name"] = "MARKET_OWNER"
        data["oracle"]["tables"]["bq_domain"] = "CUSTOM_BQ"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "schema.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            schema = SchemaMapping.load(path)
        self.assertEqual(schema.oracle.table("bq_domain"), "MARKET_OWNER.CUSTOM_BQ")

    def test_rejects_unsafe_physical_identifier(self) -> None:
        data = json.loads(Path("schema.example.json").read_text(encoding="utf-8"))
        data["oracle"]["tables"]["bq_domain"] = "BQ; DROP TABLE X"
        with self.assertRaises(ValidationError):
            SchemaMapping.model_validate(data)

    def test_sample_data_loads_into_canonical_models(self) -> None:
        chunks = list(iter_chunks_jsonl("sample_data/chunks.jsonl"))
        domains = load_bq_domains_json("sample_data/bq_taxonomy.json")
        tree = build_bq_tree(domains)
        self.assertEqual(len(chunks), 5)
        self.assertEqual(chunks[0].metadata["source"], "NEWS")
        self.assertEqual(tree.nodes["MKT_SUPPLY"].business_query[:3], "원재료")
        self.assertEqual(tree.nodes["MKT_SUPPLY"].keywords[0].name, "생산 차질")


if __name__ == "__main__":
    unittest.main()
