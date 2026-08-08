"""Runtime settings; physical queries live in PIPELINE_CONFIG_PATH.

Per-experiment knobs (direction, threshold, top-N) are not here — they come from
the UI and are snapshotted onto each run. This file holds only what stays put
between experiments: connections, the model, and limits.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Settings(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    pipeline_config_path: str = Field("./pipeline.test.json", alias="PIPELINE_CONFIG_PATH")
    hierarchy_cache_path: str = Field("./data/hierarchy.json", alias="HIERARCHY_CACHE_PATH")

    oracle_user: str = Field("", alias="ORACLE_USER")
    oracle_password: str = Field("", alias="ORACLE_PASSWORD")
    oracle_dsn: str = Field("", alias="ORACLE_DSN")
    run_startup_connection_tests: bool = Field(True, alias="RUN_STARTUP_CONNECTION_TESTS")

    openai_base_url: str = Field("", alias="OPENAI_BASE_URL")
    openai_api_key: str = Field("", alias="OPENAI_API_KEY")
    llm_model: str = Field("", alias="LLM_MODEL")
    llm_reasoning_effort: str = Field("", alias="LLM_REASONING_EFFORT")
    llm_extra_body: dict[str, Any] = Field(default_factory=dict, alias="LLM_EXTRA_BODY")
    llm_json_mode: bool = Field(True, alias="LLM_JSON_MODE")
    llm_temperature: float = Field(0.0, ge=0.0, le=2.0, alias="LLM_TEMPERATURE")
    llm_timeout_sec: float = Field(60.0, gt=0, alias="LLM_TIMEOUT_SEC")
    llm_max_retries: int = Field(2, ge=0, le=10, alias="LLM_MAX_RETRIES")
    llm_max_tokens: int = Field(1024, ge=1, alias="LLM_MAX_TOKENS")

    max_hierarchy_depth: int = Field(10, ge=1, alias="MAX_HIERARCHY_DEPTH")
    min_chunk_text_length: int = Field(10, ge=0, alias="MIN_CHUNK_TEXT_LENGTH")
    max_chunk_input_tokens: int = Field(800, ge=1, alias="MAX_CHUNK_INPUT_TOKENS")
    max_concurrent_chunks: int = Field(10, ge=1, alias="MAX_CONCURRENT_CHUNKS")
    max_concurrent_llm_calls: int = Field(10, ge=1, alias="MAX_CONCURRENT_LLM_CALLS")
    chunk_read_batch_size: int = Field(100, ge=1, alias="CHUNK_READ_BATCH_SIZE")
    progress_interval: int = Field(100, ge=1, alias="PROGRESS_INTERVAL")

    default_direction: str = Field("BACKWARD", alias="DEFAULT_DIRECTION")
    default_score_threshold: float = Field(0.5, ge=0.0, le=1.0, alias="DEFAULT_SCORE_THRESHOLD")
    default_top_n: int = Field(5, ge=1, alias="DEFAULT_TOP_N")
    default_max_candidates_per_call: int = Field(
        0, ge=0, alias="DEFAULT_MAX_CANDIDATES_PER_CALL"
    )

    log_level: str = Field("INFO", alias="LOG_LEVEL")
    log_dir: str = Field("./logs", alias="LOG_DIR")
    log_format: str = Field("json", alias="LOG_FORMAT")
    log_max_bytes: int = Field(10_485_760, ge=1, alias="LOG_MAX_BYTES")
    log_backup_count: int = Field(10, ge=0, alias="LOG_BACKUP_COUNT")
    log_include_chunk_text: bool = Field(False, alias="LOG_INCLUDE_CHUNK_TEXT")
    log_chunk_preview_chars: int = Field(100, ge=0, le=1000, alias="LOG_CHUNK_PREVIEW_CHARS")
    log_include_llm_response: bool = Field(False, alias="LOG_INCLUDE_LLM_RESPONSE")

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        value = value.upper()
        if value not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("unsupported log level")
        return value

    @field_validator("log_format")
    @classmethod
    def validate_log_format(cls, value: str) -> str:
        value = value.lower()
        if value not in {"json", "text"}:
            raise ValueError("LOG_FORMAT must be json or text")
        return value

    @field_validator("default_direction")
    @classmethod
    def validate_direction(cls, value: str) -> str:
        value = value.upper()
        if value not in {"FORWARD", "BACKWARD"}:
            raise ValueError("DEFAULT_DIRECTION must be FORWARD or BACKWARD")
        return value

    @field_validator("llm_extra_body", mode="before")
    @classmethod
    def parse_llm_extra_body(cls, value: Any) -> dict[str, Any]:
        if value is None or value == "":
            return {}
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError("LLM extra body must be a valid JSON object") from exc
        if not isinstance(value, dict):
            raise ValueError("LLM extra body must be a JSON object")
        return value

    @classmethod
    def load(cls, env_file: str | Path = ".env") -> "Settings":
        aliases = {field.alias for field in cls.model_fields.values() if field.alias}
        values: dict[str, Any] = {
            key: value
            for key, value in _read_env_file(Path(env_file)).items()
            if key in aliases
        }
        for alias in aliases:
            if alias in os.environ:
                values[alias] = os.environ[alias]
        return cls.model_validate(values)

    def validate_runtime(self) -> None:
        self.validate_llm_runtime()
        required = {
            "ORACLE_USER": self.oracle_user,
            "ORACLE_PASSWORD": self.oracle_password,
            "ORACLE_DSN": self.oracle_dsn,
            "PIPELINE_CONFIG_PATH": self.pipeline_config_path,
        }
        missing = [name for name, value in required.items() if not str(value).strip()]
        if missing:
            raise ValueError("missing required settings: " + ", ".join(missing))

    def validate_llm_runtime(self) -> None:
        required = {
            "OPENAI_BASE_URL": self.openai_base_url,
            "OPENAI_API_KEY": self.openai_api_key,
            "LLM_MODEL": self.llm_model,
        }
        missing = [name for name, value in required.items() if not str(value).strip()]
        if missing:
            raise ValueError("missing required LLM settings: " + ", ".join(missing))


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        values[key.strip()] = value
    return values
