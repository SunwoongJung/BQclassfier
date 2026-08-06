from __future__ import annotations

import unittest
import json
from pathlib import Path

from bq_tagging.config import Settings
from bq_tagging.milvus_reader import MilvusReader
from bq_tagging.pipeline_config import PipelineConfig


class FakeIterator:
    def __init__(self):
        self.pages = iter([[{"chunk_id": "1", "content": "text", "doc_id": "D"}], []])
        self.closed = False

    def next(self):
        return next(self.pages)

    def close(self):
        self.closed = True


class FakeMilvusClient:
    def __init__(self):
        self.iterator = FakeIterator()
        self.kwargs = None

    def query_iterator(self, **kwargs):
        self.kwargs = kwargs
        return self.iterator


class MilvusReaderTests(unittest.TestCase):
    def test_reads_only_configured_scalar_fields(self) -> None:
        client = FakeMilvusClient()
        settings = Settings()
        pipeline = PipelineConfig.load("pipeline.milvus.example.json")
        chunks = list(
            MilvusReader(settings, pipeline=pipeline, client=client).iter_chunks(chunk_id="1")
        )
        self.assertEqual(chunks[0].chunk_id, "1")
        self.assertEqual(
            client.kwargs["output_fields"],
            ["chunk_id", "content", "doc_id", "title", "source", "published_at"],
        )
        self.assertNotIn("vector", client.kwargs["output_fields"])
        self.assertEqual(client.kwargs["filter"], 'chunk_id == "1"')
        self.assertTrue(client.iterator.closed)

    def test_custom_collection_and_field_mapping_is_used(self) -> None:
        data = json.loads(
            Path("pipeline.milvus.example.json").read_text(encoding="utf-8")
        )
        data["sources"]["chunks"] = {
            "type": "milvus",
            "collection": "CUSTOM_CHUNKS",
            "query_filter": "",
            "fields": {
                "chunk_id": "item_key",
                "text": "raw_text",
                "document_id": None,
                "metadata": {},
            },
        }
        pipeline = PipelineConfig.model_validate(data)
        client = FakeMilvusClient()
        client.iterator.pages = iter([[{"item_key": "1", "raw_text": "text"}], []])
        chunks = list(MilvusReader(Settings(), pipeline=pipeline, client=client).iter_chunks())
        self.assertEqual(chunks[0].text, "text")
        self.assertEqual(client.kwargs["collection_name"], "CUSTOM_CHUNKS")
        self.assertEqual(client.kwargs["output_fields"], ["item_key", "raw_text"])


if __name__ == "__main__":
    unittest.main()
