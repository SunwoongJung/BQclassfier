"""FastAPI backend for the BQ classification experiment console.

Long-running experiments are driven from a background task so the SPA can poll
progress. Oracle is opened lazily so the module imports without a database.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from bq_tagging.config import Settings
from bq_tagging.experiment import ExperimentRunner, resolve_hierarchy
from bq_tagging.hierarchy import cache_exists, load_hierarchy
from bq_tagging.llm_client import OpenAICompatibleLLM
from bq_tagging.logging_config import setup_logging
from bq_tagging.models import BACKWARD, FORWARD
from bq_tagging.run_config import RunConfig, load as load_run_config, save as save_run_config
from webapp.compare import compare, settings_diff
from bq_tagging.pipeline_config import PipelineConfig
from bq_tagging.prompts import (
    PromptError,
    default_template,
    load_template,
    placeholders,
    reset_template,
    save_template,
    validate_template,
)


LOGGER = logging.getLogger(__name__)
WEB_DIR = Path(__file__).parent / "web"
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"

# uvicorn 은 자기 로거만 설정한다. 이걸 부르지 않으면 계층 조회, 청크 SELECT,
# LLM 호출 같은 단계별 로그가 콘솔 실행에서만 통째로 사라진다.
setup_logging(Settings.load())

app = FastAPI(title="BQ 분류 실험 콘솔")

_repository: Any | None = None
_llm: Any | None = None
_state: dict[str, Any] = {"running": False, "run_id": None, "summary": None, "error": None}


def settings() -> Settings:
    return Settings.load()


def repository() -> Any:
    global _repository
    if _repository is None:
        from bq_tagging.oracle_repository import OracleRepository

        _repository = OracleRepository(settings())
    return _repository


def llm() -> Any:
    global _llm
    if _llm is None:
        _llm = OpenAICompatibleLLM(settings())
    return _llm


def _query(name: str, **binds: Any) -> list[dict[str, Any]]:
    sql = (SQL_DIR / "ui" / f"{name}.sql").read_text(encoding="utf-8").strip()
    with repository()._pool.acquire() as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql, **binds)
            columns = [str(item[0]).upper() for item in cursor.description]
            rows = []
            for raw in cursor:
                row = {}
                for column, value in zip(columns, raw, strict=True):
                    read = getattr(value, "read", None)
                    row[column] = read() if callable(read) else value
                rows.append(row)
            return rows


# ------------------------------------------------------------------ 계층


@app.get("/api/hierarchy")
def hierarchy() -> dict[str, Any]:
    path = settings().hierarchy_cache_path
    if not cache_exists(path):
        return {"exists": False, "nodes": [], "level_counts": {}}
    data = load_hierarchy(path)
    return {
        "exists": True,
        "generated_at": data.generated_at,
        "source_table": data.source_table,
        "max_level": data.max_level,
        "level_counts": data.level_counts(),
        "nodes": [
            {
                "key": node.key,
                "parent_key": node.parent_key,
                "nm": node.nm,
                "level": node.level,
                "terminal": node.terminal,
                "name_path": node.name_path,
            }
            for node in sorted(data.nodes.values(), key=lambda n: (n.level, n.key))
        ],
    }


@app.post("/api/hierarchy/regenerate")
async def regenerate_hierarchy() -> dict[str, Any]:
    config = settings()
    try:
        data = await asyncio.to_thread(
            resolve_hierarchy, repository(), config, regenerate=True
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc
    return {
        "generated_at": data.generated_at,
        "node_count": len(data.nodes),
        "max_level": data.max_level,
        "level_counts": data.level_counts(),
    }


# ------------------------------------------------------------------ 프롬프트


class PromptBody(BaseModel):
    template: str


@app.get("/api/prompt")
def get_prompt() -> dict[str, Any]:
    template = load_template()
    return {
        "template": template,
        "default": default_template(),
        "placeholders": sorted(placeholders(template)),
    }


@app.post("/api/prompt")
def put_prompt(body: PromptBody) -> dict[str, str]:
    try:
        save_template(body.template)
    except PromptError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok"}


@app.post("/api/prompt/validate")
def check_prompt(body: PromptBody) -> dict[str, Any]:
    try:
        validate_template(body.template)
    except PromptError as exc:
        return {"valid": False, "message": str(exc)}
    return {"valid": True, "message": "사용 가능한 프롬프트입니다"}


@app.post("/api/prompt/reset")
def revert_prompt() -> dict[str, str]:
    return {"template": reset_template()}


# ------------------------------------------------------------------ 스키마


@app.get("/api/schema")
def get_schema() -> dict[str, Any]:
    config = settings()
    pipeline = PipelineConfig.load(config.pipeline_config_path)
    path = Path(config.pipeline_config_path)
    return {
        "path": str(path),
        "config": json.loads(path.read_text(encoding="utf-8")),
        "chunk_sql": pipeline.read_select_sql(pipeline.sources.chunks.sql_file),
        "bq_sql": pipeline.read_select_sql(pipeline.sources.bq.sql_file),
    }


@app.post("/api/schema/test")
def test_schema() -> dict[str, Any]:
    try:
        latency = repository().test_connection()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}") from exc
    return {"status": "ok", "latency_ms": round(latency, 1)}


# ------------------------------------------------------------------ 실행


class SettingsBody(BaseModel):
    """저장되는 실행 설정. 실행은 이 값만 읽는다."""

    direction: str = Field(pattern=f"^({FORWARD}|{BACKWARD})$")
    score_threshold: float = Field(ge=0.0, le=1.0)
    top_n: int = Field(ge=1, le=50)
    max_candidates_per_call: int = Field(default=0, ge=0)
    regenerate_hierarchy: bool = False
    limit: int | None = Field(default=None, ge=1)
    chunk_id: str | None = None


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    config = load_run_config(settings())
    return {k: getattr(config, k) for k in RunConfig.__slots__}


@app.post("/api/settings")
def put_settings(body: SettingsBody) -> dict[str, Any]:
    config = RunConfig(**body.model_dump())
    try:
        save_run_config(config)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok"}


@app.get("/api/run/status")
def run_status() -> dict[str, Any]:
    return dict(_state)


@app.post("/api/run")
async def start_run() -> dict[str, Any]:
    """저장된 설정으로 실행한다. 요청 본문은 받지 않는다."""
    if _state["running"]:
        raise HTTPException(status_code=409, detail="이미 실행 중입니다")
    config = settings()
    try:
        saved = load_run_config(config)
        saved.validate()
        prompt_text = load_template()
        validate_template(prompt_text)
    except (ValueError, PromptError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    run = saved.to_run_settings(config, prompt_text)

    _state.update({"running": True, "run_id": None, "summary": None, "error": None})

    async def drive() -> None:
        try:
            runner = ExperimentRunner(repository(), llm(), config)
            run_id, summary = await runner.run(
                run,
                regenerate_hierarchy=saved.regenerate_hierarchy,
                limit=saved.limit,
                chunk_id=saved.chunk_id,
                # RunSummary 는 slots 데이터클래스라 __dict__ 가 없다. vars() 는 못 쓴다.
                progress=lambda s: _state.update({"summary": asdict(s)}),
            )
            _state.update({"run_id": run_id, "summary": asdict(summary)})
        except Exception as exc:
            LOGGER.exception("실험 실행 실패")
            _state["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            _state["running"] = False

    asyncio.create_task(drive())
    return {"status": "started"}


# ------------------------------------------------------------------ 결과


@app.get("/api/runs")
def runs() -> list[dict[str, Any]]:
    return _query("select_runs")


@app.get("/api/runs/{run_id}/chunks")
def run_chunks(run_id: str, status: str | None = None) -> list[dict[str, Any]]:
    rows = _query("select_run_chunks", run_id=run_id)
    if status:
        rows = [row for row in rows if row["STATUS"] == status]
    return rows


@app.get("/api/runs/{run_id}/chunks/{chunk_id}")
def run_chunk_detail(run_id: str, chunk_id: str) -> dict[str, Any]:
    levels = _query("select_run_levels", run_id=run_id, chunk_id=chunk_id)
    if not levels:
        raise HTTPException(status_code=404, detail="해당 실행에 없는 청크입니다")
    candidates = _query("select_run_candidates", run_id=run_id, chunk_id=chunk_id)
    by_step: dict[int, list[dict[str, Any]]] = {}
    for row in candidates:
        by_step.setdefault(int(row["STEP_NO"]), []).append(row)
    return {
        "chunk_id": chunk_id,
        "steps": [
            {**level, "candidates": by_step.get(int(level["STEP_NO"]), [])}
            for level in levels
        ],
    }


@app.get("/api/compare")
def compare_runs(a: str, b: str) -> dict[str, Any]:
    if a == b:
        raise HTTPException(status_code=400, detail="서로 다른 두 실행을 골라야 합니다")
    runs = {row["RUN_ID"]: row for row in _query("select_runs")}
    if a not in runs or b not in runs:
        raise HTTPException(status_code=404, detail="없는 실행입니다")
    result = compare(_query("select_run_compare", run_a=a, run_b=b))
    return {
        "a": a,
        "b": b,
        "settings": settings_diff(runs[a], runs[b]),
        "common": result.common,
        "agreed": result.agreed,
        "disagreed": result.disagreed,
        "only_a": result.only_a,
        "only_b": result.only_b,
        "agreement_rate": result.agreement_rate,
        "same_population": result.same_population,
        "totals": {
            "a": {k: runs[a].get(k) for k in ("TAGGED_CNT", "UNTAGGED_CNT", "FAILED_CNT", "TOTAL_LLM_CALL_CNT")},
            "b": {k: runs[b].get(k) for k in ("TAGGED_CNT", "UNTAGGED_CNT", "FAILED_CNT", "TOTAL_LLM_CALL_CNT")},
        },
        "rows": result.rows,
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
