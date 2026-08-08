"""CLI entry point: run one BQ classification experiment.

Run options are not command-line flags. Direction, threshold, top-N, scope and
the hierarchy-regenerate switch all come from the configuration the UI saves, so
a run started here behaves exactly like one started from the console.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from bq_tagging.config import Settings
from bq_tagging.experiment import ExperimentRunner
from bq_tagging.llm_client import OpenAICompatibleLLM
from bq_tagging.logging_config import setup_logging
from bq_tagging.oracle_repository import OracleRepository
from bq_tagging.prompts import load_template
from bq_tagging.run_config import DEFAULT_PATH, load as load_run_config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run one BQ classification experiment using the saved configuration"
    )
    parser.add_argument(
        "--settings",
        default=DEFAULT_PATH,
        help="실행 설정 파일 경로 (기본: UI 가 저장하는 위치)",
    )
    parser.add_argument(
        "--show",
        action="store_true",
        help="설정만 출력하고 실행하지 않는다",
    )
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load()
    setup_logging(settings)
    logger = logging.getLogger(__name__)

    saved = load_run_config(settings, args.settings)
    logger.info(
        "실행 설정 | path=%s | direction=%s | threshold=%s | top_n=%s | limit=%s | chunk_id=%s | regenerate=%s",
        args.settings,
        saved.direction,
        saved.score_threshold,
        saved.top_n,
        saved.limit,
        saved.chunk_id,
        saved.regenerate_hierarchy,
    )
    if args.show:
        return 0

    settings.validate_runtime()
    run_settings = saved.to_run_settings(settings, load_template())

    repository = OracleRepository(settings)
    llm = OpenAICompatibleLLM(settings)
    try:
        if settings.run_startup_connection_tests:
            await asyncio.to_thread(repository.test_connection)
            await llm.test_connection()
        runner = ExperimentRunner(repository, llm, settings)
        run_id, summary = await runner.run(
            run_settings,
            regenerate_hierarchy=saved.regenerate_hierarchy,
            limit=saved.limit,
            chunk_id=saved.chunk_id,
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
