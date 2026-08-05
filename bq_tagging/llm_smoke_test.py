"""Run the real configured LLM against local sample data without Milvus or Oracle."""

from __future__ import annotations

import argparse
import asyncio
import logging

from .bq_tree import build_bq_tree
from .config import Settings
from .dfs_tagger import DfsTagger
from .llm_client import OpenAICompatibleLLM
from .local_data import iter_chunks_jsonl, load_bq_domains_json
from .models import TaggingStatus


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="BQ tagging LLM smoke test")
    parser.add_argument("--env", default=".env", help="environment file")
    parser.add_argument("--chunks", default="sample_data/chunks.jsonl")
    parser.add_argument("--bq", default="sample_data/bq_taxonomy.json")
    parser.add_argument("--chunk-id", default="CHUNK_001")
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load(args.env)
    settings.validate_llm_runtime()
    logging.basicConfig(level=settings.log_level)
    chunks = {
        chunk.chunk_id: chunk for chunk in iter_chunks_jsonl(args.chunks)
    }
    if args.chunk_id not in chunks:
        raise ValueError(f"chunk not found: {args.chunk_id}")
    domains = load_bq_domains_json(args.bq)
    tree = build_bq_tree(domains, max_depth=settings.max_dfs_depth)
    llm = OpenAICompatibleLLM(settings)
    try:
        response = await DfsTagger(tree, llm, settings).tag(chunks[args.chunk_id])
    finally:
        await llm.close()
    print(response.model_dump_json(indent=2))
    return 1 if response.tagging_status == TaggingStatus.FAILED else 0


def main() -> int:
    return asyncio.run(run(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
