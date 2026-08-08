"""Persisted run configuration — the single source of truth for how a run executes.

The UI edits this file and the CLI reads it, so an experiment behaves the same
whichever way it is started. Nothing about a run is passed as a command-line
option: reproducing a run means pointing at the same saved configuration, not
remembering which flags were typed.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import Settings
from .models import BACKWARD, FORWARD, RunSettings


DEFAULT_PATH = "./data/run_settings.json"


@dataclass(slots=True)
class RunConfig:
    direction: str = BACKWARD
    score_threshold: float = 0.5
    top_n: int = 5
    max_candidates_per_call: int = 0
    regenerate_hierarchy: bool = False
    limit: int | None = None
    chunk_id: str | None = None

    def validate(self) -> None:
        if self.direction not in {FORWARD, BACKWARD}:
            raise ValueError(f"방향은 {FORWARD} 또는 {BACKWARD} 여야 합니다")
        if not 0.0 <= self.score_threshold <= 1.0:
            raise ValueError("기준 점수는 0.0 과 1.0 사이여야 합니다")
        if self.top_n < 1:
            raise ValueError("상위 N 은 1 이상이어야 합니다")
        if self.max_candidates_per_call < 0:
            raise ValueError("배치 분할 크기는 음수일 수 없습니다")
        if self.limit is not None and self.limit < 1:
            raise ValueError("청크 수는 1 이상이어야 합니다")

    def to_run_settings(self, settings: Settings, prompt_text: str) -> RunSettings:
        return RunSettings(
            direction=self.direction,
            score_threshold=self.score_threshold,
            top_n=self.top_n,
            max_candidates_per_call=self.max_candidates_per_call,
            llm_model=settings.llm_model,
            prompt_text=prompt_text,
        )


def defaults_from(settings: Settings) -> RunConfig:
    return RunConfig(
        direction=settings.default_direction,
        score_threshold=settings.default_score_threshold,
        top_n=settings.default_top_n,
        max_candidates_per_call=settings.default_max_candidates_per_call,
    )


def load(settings: Settings, path: str | Path = DEFAULT_PATH) -> RunConfig:
    """Saved configuration, falling back to the .env defaults on first use."""
    source = Path(path)
    if not source.exists():
        return defaults_from(settings)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"잘못된 실행 설정 파일 {source}: {exc}") from exc
    base = defaults_from(settings)
    known = {field for field in RunConfig.__slots__}
    for key, value in data.items():
        if key in known:
            setattr(base, key, value)
    base.validate()
    return base


def save(config: RunConfig, path: str | Path = DEFAULT_PATH) -> Path:
    config.validate()
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(asdict(config), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return target
