"""Read-mostly review API over one batch of tagging results.

Suspicion signals are computed here rather than in SQL so the thresholds stay
next to the classifier settings that produced the scores. A batch is a closed
unit: nothing here joins across BATCH_ID.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import oracledb
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from bq_tagging.config import Settings
from ui.signals import UNDER_TAGGED, signals, under_tagged


SQL_DIR = Path(__file__).parent / "sql"
STATIC_DIR = Path(__file__).parent / "static"


def _sql(name: str) -> str:
    return (SQL_DIR / f"{name}.sql").read_text(encoding="utf-8").strip()


app = FastAPI(title="BQ tagging review")

_pool: Any | None = None


def pool() -> Any:
    """Create the pool on first query so the module imports without a database."""
    global _pool
    if _pool is None:
        settings = Settings.load()
        _pool = oracledb.create_pool(
            user=settings.oracle_user,
            password=settings.oracle_password,
            dsn=settings.oracle_dsn,
            min=1,
            max=4,
            increment=1,
        )
    return _pool


def _rows(sql: str, **binds: Any) -> list[dict[str, Any]]:
    with pool().acquire() as connection:
        with connection.cursor() as cursor:
            cursor.execute(sql, **binds)
            columns = [str(item[0]).upper() for item in cursor.description]
            out = []
            for raw in cursor:
                row = {}
                for name, value in zip(columns, raw, strict=True):
                    read = getattr(value, "read", None)
                    row[name] = read() if callable(read) else value
                out.append(row)
            return out


@app.get("/api/batches")
def batches() -> list[dict[str, Any]]:
    return _rows(_sql("select_batches"))


@app.get("/api/suspects")
def suspects(batch_id: str) -> dict[str, Any]:
    rows = _rows(_sql("select_suspects"), batch_id=batch_id)

    by_chunk: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_chunk.setdefault(row["CHUNK_ID"], []).append(row)

    items: list[dict[str, Any]] = []
    for chunk_id, candidates in by_chunk.items():
        best_select = under_tagged(candidates)

        for row in candidates:
            found = signals(row)
            if best_select is not None and row["SELECT_SCORE"] == best_select:
                found.append(UNDER_TAGGED)
            if not found and row["ACCEPTED_YN"] != "Y" and not row["VERDICT"]:
                continue
            items.append(
                {
                    "chunk_id": chunk_id,
                    "bqdomain_key": row["BQDOMAIN_KEY"],
                    "bqdomain_nm": row["BQDOMAIN_NM"],
                    "name_path": row["NAME_PATH"],
                    "select_score": row["SELECT_SCORE"],
                    "confirm_score": row["CONFIRM_SCORE"],
                    "accepted": row["ACCEPTED_YN"] == "Y",
                    "reject_reason": row["REJECT_REASON"],
                    "rationale": row["RATIONALE"],
                    "verdict": row["VERDICT"],
                    "signals": found,
                    "text_preview": row["TEXT_PREVIEW"] or "",
                }
            )

    counts: dict[str, int] = {}
    for item in items:
        for signal in item["signals"]:
            counts[signal] = counts.get(signal, 0) + 1
    return {
        "items": items,
        "signal_counts": counts,
        "suspect_count": sum(1 for item in items if item["signals"]),
        "wrong_count": sum(1 for item in items if item["verdict"] == "WRONG"),
    }


@app.get("/api/chunk")
def chunk(batch_id: str, chunk_id: str) -> dict[str, Any]:
    rows = _rows(_sql("select_chunk_detail"), batch_id=batch_id, chunk_id=chunk_id)
    if not rows:
        raise HTTPException(status_code=404, detail="chunk not found in this batch")
    return {
        "chunk_id": chunk_id,
        "chunk_text": rows[0]["CHUNK_TEXT"] or "",
        "source_type": rows[0]["SOURCE_TYPE"],
        "candidates": [
            {
                "bqdomain_key": row["BQDOMAIN_KEY"],
                "bqdomain_nm": row["BQDOMAIN_NM"],
                "name_path": row["NAME_PATH"],
                "rank_no": row["RANK_NO"],
                "select_score": row["SELECT_SCORE"],
                "confirm_score": row["CONFIRM_SCORE"],
                "accepted": row["ACCEPTED_YN"] == "Y",
                "reject_reason": row["REJECT_REASON"],
                "evidence": json.loads(row["EVIDENCE"] or "[]"),
                "rationale": row["RATIONALE"],
                "evidence_verified": row["EVIDENCE_VERIFIED_YN"] == "Y",
                "verdict": row["VERDICT"],
                "signals": signals(row),
            }
            for row in rows
        ],
    }


class Review(BaseModel):
    batch_id: str
    chunk_id: str
    bqdomain_key: str
    verdict: str = Field(pattern="^(CORRECT|WRONG|MISSED|AMBIGUOUS)$")
    reviewer_id: str = "reviewer"
    comments: str | None = None


@app.post("/api/review")
def review(body: Review) -> dict[str, str]:
    with pool().acquire() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                _sql("merge_review"),
                batch_id=body.batch_id,
                chunk_id=body.chunk_id,
                bqdomain_key=body.bqdomain_key,
                verdict=body.verdict,
                reviewer_id=body.reviewer_id,
                comments=body.comments,
            )
        connection.commit()
    return {"status": "ok"}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
