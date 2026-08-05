"""CLI entry point for the BQ tagging batch."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid

from bq_tagging.batch_runner import BatchRunner
from bq_tagging.bq_tree import build_bq_tree
from bq_tagging.config import Settings
from bq_tagging.dfs_tagger import DfsTagger
from bq_tagging.llm_client import OpenAICompatibleLLM
from bq_tagging.logging_config import setup_logging
from bq_tagging.milvus_reader import MilvusReader
from bq_tagging.oracle_repository import OracleRepository
from bq_tagging.pipeline_config import MilvusChunkSource, PipelineConfig


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Milvus-based DFS BQ tagging batch")
    parser.add_argument("--limit", type=int, help="maximum chunks to process")
    parser.add_argument("--chunk-id", help="process exactly one chunk ID")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    return args


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load()
    pipeline = PipelineConfig.load(settings.pipeline_config_path)
    settings.validate_runtime(
        require_milvus=isinstance(pipeline.sources.chunks, MilvusChunkSource)
    )
    setup_logging(settings)
    logger = logging.getLogger(__name__)
    batch_id = uuid.uuid4().hex
    logger.info("Batch starting", extra={"batch_id": batch_id})

    repository: OracleRepository | None = None
    reader: MilvusReader | None = None
    llm: OpenAICompatibleLLM | None = None
    try:
        repository = OracleRepository(settings, pipeline)
        if isinstance(pipeline.sources.chunks, MilvusChunkSource):
            reader = MilvusReader(settings, pipeline)
            chunks = reader.iter_chunks(limit=args.limit, chunk_id=args.chunk_id)
        else:
            chunks = repository.iter_chunks(limit=args.limit, chunk_id=args.chunk_id)
        llm = OpenAICompatibleLLM(settings)
        domains = await asyncio.to_thread(repository.load_bq_domains)
        tree = build_bq_tree(domains, settings.max_dfs_depth)
        tagger = DfsTagger(tree, llm, settings)
        runner = BatchRunner(tagger, repository, settings)
        await runner.run(chunks, batch_id=batch_id)
        return 0
    finally:
        if llm is not None:
            await llm.close()
        if reader is not None:
            reader.close()
        if repository is not None:
            repository.close()


def main() -> int:
    try:
        return asyncio.run(run(parse_args()))
    except Exception as exc:
        if logging.getLogger().handlers:
            logging.getLogger(__name__).exception("Batch startup failed")
        else:
            print(f"Batch startup failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
