"""Streaming scalar-only reads from Milvus."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from .config import Settings
from .models import Chunk
from .pipeline_config import MilvusChunkSource, PipelineConfig


class MilvusReader:
    def __init__(
        self,
        settings: Settings,
        pipeline: PipelineConfig | None = None,
        client: Any | None = None,
    ):
        self.settings = settings
        self.pipeline = pipeline or PipelineConfig.load(settings.pipeline_config_path)
        mapping = self.pipeline.sources.chunks
        if not isinstance(mapping, MilvusChunkSource):
            raise ValueError("configured chunk source is not Milvus")
        self.mapping = mapping
        if client is None:
            try:
                from pymilvus import MilvusClient
            except ImportError as exc:  # pragma: no cover - depends on runtime installation
                raise RuntimeError("Install dependencies with: pip install -r requirements.txt") from exc
            kwargs: dict[str, Any] = {
                "uri": settings.milvus_uri,
                "db_name": settings.milvus_database,
            }
            if settings.milvus_token:
                kwargs["token"] = settings.milvus_token
            else:
                if settings.milvus_user:
                    kwargs["user"] = settings.milvus_user
                if settings.milvus_password:
                    kwargs["password"] = settings.milvus_password
            client = MilvusClient(**kwargs)
        self._client = client

    def iter_chunks(
        self, *, limit: int | None = None, chunk_id: str | None = None
    ) -> Iterator[Chunk]:
        expression = self.mapping.query_filter.strip()
        fields = self.mapping.fields
        if chunk_id is not None:
            exact = f"{fields.chunk_id} == {json.dumps(chunk_id)}"
            expression = f"({expression}) and ({exact})" if expression else exact
        output_fields = list(
            dict.fromkeys(
                [
                    fields.chunk_id,
                    fields.text,
                    *([fields.document_id] if fields.document_id else []),
                    *fields.metadata.values(),
                ]
            )
        )
        iterator = self._client.query_iterator(
            collection_name=self.mapping.collection,
            batch_size=self.settings.chunk_read_batch_size,
            filter=expression,
            output_fields=output_fields,
        )
        emitted = 0
        try:
            while True:
                rows = iterator.next()
                if not rows:
                    break
                for row in rows:
                    if limit is not None and emitted >= limit:
                        return
                    yield Chunk(
                        chunk_id=str(row[fields.chunk_id]),
                        text=str(row.get(fields.text) or ""),
                        doc_id=(
                            str(row[fields.document_id])
                            if fields.document_id and row.get(fields.document_id) is not None
                            else None
                        ),
                        metadata={
                            logical_name: row.get(physical_name)
                            for logical_name, physical_name in fields.metadata.items()
                            if row.get(physical_name) is not None
                        },
                    )
                    emitted += 1
        finally:
            iterator.close()

    def close(self) -> None:
        close = getattr(self._client, "close", None)
        if close is not None:
            close()
