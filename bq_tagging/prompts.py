"""Prompt builders for candidate selection and final confirmation."""

from __future__ import annotations

import json

from .models import BQLeaf


SYSTEM_PROMPT = (
    "You classify a document chunk against only the supplied BQ candidates. "
    "Return valid JSON only. Never invent keys or keywords. "
    "Every relevance_score must be a decimal number from 0.0 to 1.0 inclusive; "
    "never use a 1-5, 1-10, or percentage scale."
)

RELEVANCE_SCORE_RULE = (
    "Use a decimal relevance_score from 0.0 to 1.0 inclusive. "
    "Never use a 1-5, 1-10, or percentage scale. "
)


def _candidate(leaf: BQLeaf, *, full: bool) -> dict[str, object]:
    """Build one candidate entry, omitting empty fields to keep the list small.

    The selection prompt carries every terminal path, so a few wasted tokens per
    row multiply by the size of the taxonomy.
    """
    payload: dict[str, object] = {
        "bqdomain_key": leaf.key,
        "path": leaf.path_text,
    }
    if leaf.description:
        payload["description"] = leaf.description
    if full:
        if leaf.name != leaf.path_text:
            payload["name"] = leaf.name
        if leaf.business_query:
            payload["business_query"] = leaf.business_query
    return payload


def selection_prompt(text: str, leaves: list[BQLeaf], max_results: int) -> str:
    """Ask for the best few paths out of the whole taxonomy in one call.

    Only the selected keys come back, so the output stays flat no matter how many
    candidates go in.
    """
    payload = [_candidate(leaf, full=False) for leaf in leaves]
    return (
        f"Select at most {max_results} candidates most relevant to the chunk. "
        "Return only the selected ones, best first, and omit everything else. "
        "Return an empty results list when nothing is relevant. "
        f"{RELEVANCE_SCORE_RULE}Return "
        '{"results":[{"bqdomain_key":"...","relevance_score":0.0}]}.\n'
        f"Candidates: {json.dumps(payload, ensure_ascii=False)}\n"
        f"Chunk: {text}"
    )


def confirmation_prompt(
    text: str,
    leaves: list[BQLeaf],
    *,
    max_evidence: int = 2,
    max_evidence_chars: int = 200,
) -> str:
    """Re-judge the shortlist with full context and demand verbatim evidence."""
    payload = [_candidate(leaf, full=True) for leaf in leaves]
    keywords = {
        leaf.key: [{"seqno": item.seqno, "name": item.name} for item in leaf.keywords]
        for leaf in leaves
        if leaf.keywords
    }
    return (
        "Judge each shortlisted BQ against the chunk independently and drop the ones "
        "the chunk does not support. "
        f"{RELEVANCE_SCORE_RULE}"
        "Select keywords only from the allowed list for that same bqdomain_key, and only "
        "when the chunk directly mentions one or gives strong, specific evidence for it. "
        "A keyword being generally related to the BQ is not enough. "
        "Return an empty target_keywords list when no allowed keyword is supported.\n"
        'Return {"results":[{"bqdomain_key":"...","relevance_score":0.0,'
        '"evidence":["..."],"rationale":"...",'
        '"target_keywords":[{"seqno":1,"name":"..."}]}]}.\n'
        f"evidence must be copied verbatim from the chunk, at most {max_evidence} item(s), "
        f"each at most {max_evidence_chars} characters. Never paraphrase, translate, or "
        "summarize evidence; a quote that does not appear in the chunk is a failure. "
        "rationale must be one short Korean sentence explaining the score.\n"
        f"Shortlist: {json.dumps(payload, ensure_ascii=False)}\n"
        f"Allowed keywords by bqdomain_key: {json.dumps(keywords, ensure_ascii=False)}\n"
        f"Chunk: {text}"
    )
