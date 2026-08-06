"""CLI entry point for the BQ tagging batch."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import uuid
from collections.abc import Awaitable
from typing import TypeVar

from bq_tagging.batch_runner import BatchRunner
from bq_tagging.bq_tree import build_bq_tree
from bq_tagging.config import Settings
from bq_tagging.dfs_tagger import DfsTagger
from bq_tagging.llm_client import OpenAICompatibleLLM
from bq_tagging.logging_config import setup_logging
from bq_tagging.milvus_reader import MilvusReader
from bq_tagging.oracle_repository import OracleRepository
from bq_tagging.pipeline_config import MilvusChunkSource, PipelineConfig


ResultT = TypeVar("ResultT")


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
    logger.info(
        "Pipeline loaded | path=%s | chunk_source=%s",
        settings.pipeline_config_path,
        pipeline.sources.chunks.type,
    )
    logger.info("Batch starting", extra={"batch_id": batch_id})

    repository: OracleRepository | None = None
    reader: MilvusReader | None = None
    llm: OpenAICompatibleLLM | None = None
    try:
        logger.info("Oracle pool initialization starting")
        repository = await _await_with_progress(
            asyncio.to_thread(OracleRepository, settings, pipeline),
            logger,
            "Oracle pool initialization",
        )
        logger.info("Oracle pool initialization completed")
        llm = OpenAICompatibleLLM(settings)

        if settings.run_startup_connection_tests:
            logger.info("Oracle connection test starting")
            try:
                oracle_latency_ms = await _await_with_progress(
                    asyncio.to_thread(repository.test_connection),
                    logger,
                    "Oracle connection test",
                )
            except Exception:
                logger.exception("Oracle connection test failed")
                raise
            logger.info(
                "Oracle connection test succeeded | latency_ms=%.1f",
                oracle_latency_ms,
            )

            logger.info("LLM connection tests starting")
            try:
                await _await_with_progress(
                    llm.test_connection(), logger, "LLM connection tests"
                )
            except Exception:
                logger.exception("LLM connection tests failed")
                raise
            logger.info("LLM connection tests completed")
        else:
            logger.info("Startup connection tests skipped by configuration")

        if isinstance(pipeline.sources.chunks, MilvusChunkSource):
            reader = MilvusReader(settings, pipeline)
            chunks = reader.iter_chunks(limit=args.limit, chunk_id=args.chunk_id)
            chunk_source = "milvus"
        else:
            chunks = repository.iter_chunks(limit=args.limit, chunk_id=args.chunk_id)
            chunk_source = "oracle_sql"
        logger.info(
            "Chunk source ready | source=%s | limit=%s | chunk_id=%s",
            chunk_source,
            args.limit,
            args.chunk_id,
        )

        logger.info("BQ domain load starting")
        domains = await _await_with_progress(
            asyncio.to_thread(repository.load_bq_domains),
            logger,
            "BQ domain load",
        )
        logger.info("BQ domain load completed | domain_count=%s", len(domains))
        tree = build_bq_tree(domains, settings.max_dfs_depth)
        logger.info(
            "BQ tree build completed | node_count=%s | root_count=%s",
            len(tree.nodes),
            len(tree.roots),
        )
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


async def _await_with_progress(
    awaitable: Awaitable[ResultT],
    logger: logging.Logger,
    operation: str,
    interval_seconds: float = 10.0,
) -> ResultT:
    """Await an operation while periodically reporting that it is still running."""
    task = asyncio.ensure_future(awaitable)
    started = asyncio.get_running_loop().time()
    while True:
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=interval_seconds)
        except TimeoutError:
            elapsed = asyncio.get_running_loop().time() - started
            logger.info(
                "%s still in progress | elapsed_sec=%.0f",
                operation,
                elapsed,
            )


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
