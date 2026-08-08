"""CLI entry point: run one BQ classification experiment."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from bq_tagging.config import Settings
from bq_tagging.experiment import ExperimentRunner
from bq_tagging.llm_client import OpenAICompatibleLLM
from bq_tagging.logging_config import setup_logging
from bq_tagging.models import RunSettings
from bq_tagging.oracle_repository import OracleRepository
from bq_tagging.prompts import load_template


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="BQ level-BFS classification run")
    parser.add_argument("--direction", choices=["FORWARD", "BACKWARD"])
    parser.add_argument("--threshold", type=float, help="생존 기준 점수")
    parser.add_argument("--top-n", type=int, help="레벨마다 남길 상위 개수")
    parser.add_argument("--limit", type=int, help="처리할 최대 청크 수")
    parser.add_argument("--chunk-id", help="청크 하나만 처리")
    parser.add_argument(
        "--regenerate-hierarchy",
        action="store_true",
        help="캐시를 무시하고 Oracle 에서 계층을 다시 만든다",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load()
    settings.validate_runtime()
    setup_logging(settings)
    logger = logging.getLogger(__name__)

    run_settings = RunSettings(
        direction=args.direction or settings.default_direction,
        score_threshold=(
            args.threshold if args.threshold is not None else settings.default_score_threshold
        ),
        top_n=args.top_n or settings.default_top_n,
        max_candidates_per_call=settings.default_max_candidates_per_call,
        llm_model=settings.llm_model,
        prompt_text=load_template(),
    )

    repository = OracleRepository(settings)
    llm = OpenAICompatibleLLM(settings)
    try:
        if settings.run_startup_connection_tests:
            await asyncio.to_thread(repository.test_connection)
            await llm.test_connection()
        runner = ExperimentRunner(repository, llm, settings)
        run_id, summary = await runner.run(
            run_settings,
            regenerate_hierarchy=args.regenerate_hierarchy,
            limit=args.limit,
            chunk_id=args.chunk_id,
        )
        logger.info("run_id=%s | %s", run_id, summary)
        return 1 if summary.failed_cnt or summary.err_msg else 0
    finally:
        await llm.close()
        repository.close()


def main() -> int:
    try:
        return asyncio.run(run(parse_args()))
    except Exception as exc:
        if logging.getLogger().handlers:
            logging.getLogger(__name__).exception("실행 실패")
        else:
            print(f"실행 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
