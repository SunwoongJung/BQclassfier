"""Why a candidate is worth a human look.

Prioritization only — never a verdict. The review UI decides what to show first;
whether a tag is right stays a human call, because the tagging criteria are not
settled yet.
"""

from __future__ import annotations

from typing import Any


BOUNDARY_LOW = 0.50
BOUNDARY_HIGH = 0.60
GAP_THRESHOLD = 0.30
UNDER_TAGGED_SELECT = 0.70

UNVERIFIED = "근거 미검증"
NOT_RETURNED = "확정 누락"
BOUNDARY = "점수 경계"
GAP = "선별↔확정 괴리"
UNDER_TAGGED = "과소 태깅"


def signals(row: dict[str, Any]) -> list[str]:
    found: list[str] = []
    accepted = row.get("ACCEPTED_YN") == "Y"
    select_score = row.get("SELECT_SCORE") or 0
    confirm_score = row.get("CONFIRM_SCORE")

    # 탈락한 후보의 근거는 결과에 영향이 없으므로 검토 대상이 아니다.
    if accepted and row.get("EVIDENCE_VERIFIED_YN") == "N":
        found.append(UNVERIFIED)
    if row.get("REJECT_REASON") == "NOT_RETURNED":
        found.append(NOT_RETURNED)
    if confirm_score is not None:
        if BOUNDARY_LOW <= confirm_score <= BOUNDARY_HIGH:
            found.append(BOUNDARY)
        if select_score - confirm_score >= GAP_THRESHOLD:
            found.append(GAP)
    return found


def under_tagged(candidates: list[dict[str, Any]]) -> float | None:
    """Best select score when nothing survived confirmation, else None.

    A chunk where selection found a strong match but confirmation dropped every
    candidate is the shape of an over-strict confirmation prompt.
    """
    if any(row.get("ACCEPTED_YN") == "Y" for row in candidates):
        return None
    best = max((row.get("SELECT_SCORE") or 0) for row in candidates)
    return best if best >= UNDER_TAGGED_SELECT else None
