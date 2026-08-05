"""Small prompt builders for intermediate and terminal BQ evaluation."""

from __future__ import annotations

import json

from .models import BQNode


SYSTEM_PROMPT = (
    "You classify a document chunk against only the supplied BQ candidates. "
    "Return valid JSON only. Never invent keys or keywords."
)


def intermediate_prompt(text: str, candidates: list[BQNode]) -> str:
    payload = [
        {
            "bqdomain_key": node.key,
            "name": node.name,
            "path": node.path_text,
            "business_query": node.business_query,
            "description": node.description,
            "include_criteria": node.include_criteria,
            "exclude_criteria": node.exclude_criteria,
        }
        for node in candidates
    ]
    return (
        "Evaluate every candidate for relevance to the chunk. Return "
        '{"results":[{"bqdomain_key":"...","relevance_score":0.0}]}.\n'
        f"Candidates: {json.dumps(payload, ensure_ascii=False)}\n"
        f"Chunk: {text}"
    )


def leaf_prompt(text: str, node: BQNode) -> str:
    keywords = [{"seqno": item.seqno, "name": item.name} for item in node.keywords]
    candidate = {
        "bqdomain_key": node.key,
        "name": node.name,
        "path": node.path_text,
        "business_query": node.business_query,
        "description": node.description,
        "include_criteria": node.include_criteria,
        "exclude_criteria": node.exclude_criteria,
    }
    return (
        "Evaluate this final BQ and select zero or more keywords only from the allowed list. "
        "Select a keyword only when the chunk directly mentions it or provides strong, specific "
        "evidence for it. A keyword being generally related to the BQ is not enough. "
        "Return an empty target_keywords list when no allowed keyword is supported. "
        'Return {"relevance_score":0.0,"target_keywords":[{"seqno":1,"name":"..."}]}.\n'
        f"BQ: {json.dumps(candidate, ensure_ascii=False)}\n"
        f"Allowed keywords: {json.dumps(keywords, ensure_ascii=False)}\n"
        f"Chunk: {text}"
    )
