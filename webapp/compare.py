"""Compare two runs chunk by chunk.

Runs are closed units, so nothing here reads across them at execution time — this
is an after-the-fact view. A comparison only means something when both runs saw
the same chunks, so the population difference is reported first rather than
buried: agreement measured over a shifting population is not agreement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


AGREE = "일치"
DISAGREE = "불일치"
ONLY_A = "A만"
ONLY_B = "B만"


def _keys(value: Any) -> str:
    return (value or "").strip()


@dataclass(slots=True)
class Comparison:
    rows: list[dict[str, Any]] = field(default_factory=list)
    common: int = 0
    agreed: int = 0
    disagreed: int = 0
    only_a: int = 0
    only_b: int = 0

    @property
    def agreement_rate(self) -> float:
        return round(self.agreed / self.common, 4) if self.common else 0.0

    @property
    def same_population(self) -> bool:
        return self.only_a == 0 and self.only_b == 0


def compare(rows: list[dict[str, Any]]) -> Comparison:
    """Fold the joined chunk rows into per-chunk verdicts and totals."""
    result = Comparison()
    for row in rows:
        a_present = row.get("A_STATUS") is not None
        b_present = row.get("B_STATUS") is not None
        a_keys = _keys(row.get("A_KEYS"))
        b_keys = _keys(row.get("B_KEYS"))

        if a_present and b_present:
            verdict = AGREE if a_keys == b_keys else DISAGREE
            result.common += 1
            if verdict == AGREE:
                result.agreed += 1
            else:
                result.disagreed += 1
        elif a_present:
            verdict = ONLY_A
            result.only_a += 1
        else:
            verdict = ONLY_B
            result.only_b += 1

        result.rows.append(
            {
                "chunk_id": row.get("CHUNK_ID"),
                "verdict": verdict,
                "a_status": row.get("A_STATUS"),
                "b_status": row.get("B_STATUS"),
                "a_keys": a_keys,
                "b_keys": b_keys,
                "a_calls": row.get("A_CALLS"),
                "b_calls": row.get("B_CALLS"),
                "a_ms": row.get("A_MS"),
                "b_ms": row.get("B_MS"),
                "text_preview": row.get("TEXT_PREVIEW") or "",
            }
        )
    # 불일치를 먼저 보여준다. 확인할 가치가 있는 건 그쪽이다.
    order = {DISAGREE: 0, ONLY_A: 1, ONLY_B: 2, AGREE: 3}
    result.rows.sort(key=lambda r: (order[r["verdict"]], r["chunk_id"] or ""))
    return result


def settings_diff(run_a: dict[str, Any], run_b: dict[str, Any]) -> list[dict[str, Any]]:
    """Which knobs differ between the two runs, prompt text included."""
    fields = [
        ("DIRECTION", "방향"),
        ("SCORE_THRESHOLD", "기준 점수"),
        ("TOP_N", "상위 N"),
        ("LLM_MODEL", "모델"),
        ("HIERARCHY_NODE_CNT", "계층 노드"),
        ("HIERARCHY_MAX_LVL", "최대 레벨"),
        ("PROMPT_TEXT", "프롬프트"),
    ]
    out = []
    for column, label in fields:
        a, b = run_a.get(column), run_b.get(column)
        out.append(
            {
                "label": label,
                "a": a,
                "b": b,
                "same": a == b,
                "truncate": column == "PROMPT_TEXT",
            }
        )
    return out
