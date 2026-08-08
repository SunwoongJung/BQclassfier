"""Prompt template loading, placeholder validation, and rendering.

The instruction text is a file people edit from the UI. The hierarchy and chunk
are filled in by code, so an edit cannot silently break the contract: saving
fails loudly when a required placeholder is missing.

Placeholders use $name rather than {name} because the template carries a literal
JSON example, and brace syntax would collide with it.
"""

from __future__ import annotations

import json
from pathlib import Path
from string import Template

from .hierarchy import HierarchyNode
from .models import FORWARD


PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
TEMPLATE_PATH = PROMPT_DIR / "level_judgment.txt"
DEFAULT_PATH = PROMPT_DIR / "level_judgment.default"

SYSTEM_PROMPT = (
    "You classify a document chunk against only the supplied BQ candidates. "
    "Return valid JSON only. Never invent keys. "
    "Every relevance_score must be a decimal number from 0.0 to 1.0 inclusive."
)

REQUIRED_PLACEHOLDERS = frozenset({"candidates", "chunk", "top_n"})
OPTIONAL_PLACEHOLDERS = frozenset({"level", "direction"})
KNOWN_PLACEHOLDERS = REQUIRED_PLACEHOLDERS | OPTIONAL_PLACEHOLDERS


class PromptError(ValueError):
    pass


def placeholders(template: str) -> set[str]:
    return set(Template(template).get_identifiers())


def validate_template(template: str) -> None:
    if not template.strip():
        raise PromptError("프롬프트가 비어 있습니다")
    if not Template(template).is_valid():
        raise PromptError("자리표시자 문법이 잘못되었습니다 ($ 는 $$ 로 씁니다)")
    found = placeholders(template)
    missing = sorted(REQUIRED_PLACEHOLDERS - found)
    if missing:
        raise PromptError(
            "필수 자리표시자가 빠졌습니다: " + ", ".join("$" + name for name in missing)
        )
    unknown = sorted(found - KNOWN_PLACEHOLDERS)
    if unknown:
        raise PromptError(
            "알 수 없는 자리표시자입니다: " + ", ".join("$" + name for name in unknown)
        )


def default_template() -> str:
    return DEFAULT_PATH.read_text(encoding="utf-8")


def load_template() -> str:
    """Edited template if present, otherwise the shipped default."""
    if TEMPLATE_PATH.exists():
        return TEMPLATE_PATH.read_text(encoding="utf-8")
    return default_template()


def save_template(template: str) -> None:
    validate_template(template)
    TEMPLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    TEMPLATE_PATH.write_text(template, encoding="utf-8")


def reset_template() -> str:
    template = default_template()
    save_template(template)
    return template


def candidate_payload(nodes: list[HierarchyNode]) -> str:
    return json.dumps(
        [{"key": node.key, "nm": node.nm, "path": node.name_path} for node in nodes],
        ensure_ascii=False,
    )


def render(
    template: str,
    *,
    nodes: list[HierarchyNode],
    chunk_text: str,
    top_n: int,
    level: int,
    direction: str,
) -> str:
    validate_template(template)
    return Template(template).substitute(
        candidates=candidate_payload(nodes),
        chunk=chunk_text,
        top_n=min(top_n, len(nodes)),
        level=level,
        direction="top-down" if direction == FORWARD else "bottom-up",
    )
