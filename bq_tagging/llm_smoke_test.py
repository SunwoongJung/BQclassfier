"""Run the real configured LLM against local sample data without Milvus or Oracle."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path
from time import perf_counter

from .bq_tree import build_bq_tree
from .config import Settings
from .dfs_tagger import DfsTagger
from .llm_client import OpenAICompatibleLLM
from .local_data import iter_chunks_jsonl, load_bq_domains_json
from .logging_config import setup_logging
from .models import TaggingStatus


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="BQ tagging LLM smoke test")
    parser.add_argument("--env", default=".env", help="environment file")
    parser.add_argument("--chunks", default="sample_data/chunks.jsonl")
    parser.add_argument("--bq", default="sample_data/bq_taxonomy.json")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--chunk-id", help="process one chunk; default is CHUNK_001")
    target.add_argument("--all", action="store_true", help="process every chunk sequentially")
    parser.add_argument("--output", help="optional JSONL output file")
    parser.add_argument("--print-json", action="store_true", help="print full JSON with --output")
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load(args.env)
    settings.validate_llm_runtime()
    setup_logging(settings)
    chunks = list(iter_chunks_jsonl(args.chunks))
    if not args.all:
        chunk_id = args.chunk_id or "CHUNK_001"
        chunks = [chunk for chunk in chunks if chunk.chunk_id == chunk_id]
        if not chunks:
            raise ValueError(f"chunk not found: {chunk_id}")
    domains = load_bq_domains_json(args.bq)
    tree = build_bq_tree(domains, max_depth=settings.max_dfs_depth)
    llm = OpenAICompatibleLLM(settings)
    responses = []
    try:
        tagger = DfsTagger(tree, llm, settings)
        for index, chunk in enumerate(chunks, start=1):
            started = perf_counter()
            logging.info(
                "진행 | %s/%s | chunk=%s", index, len(chunks), chunk.chunk_id
            )
            response = await tagger.tag(chunk)
            responses.append(response)
            logging.info(
                "진행 완료 | %s/%s | chunk=%s | status=%s | elapsed=%.2fs",
                index,
                len(chunks),
                chunk.chunk_id,
                response.tagging_status,
                perf_counter() - started,
            )
    finally:
        await llm.close()
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            "".join(response.model_dump_json() + "\n" for response in responses),
            encoding="utf-8",
        )
        logging.info("Wrote %s result(s) to %s", len(responses), output_path)
    if not args.output or args.print_json:
        print(
            json.dumps(
                [response.model_dump(mode="json") for response in responses],
                ensure_ascii=False,
                indent=2,
            )
        )
    failed = sum(response.tagging_status == TaggingStatus.FAILED for response in responses)
    logging.info("Smoke test completed: total=%s failed=%s", len(responses), failed)
    return 1 if failed else 0


def main() -> int:
    return asyncio.run(run(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
