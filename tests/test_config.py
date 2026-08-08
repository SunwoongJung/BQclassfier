from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydantic import ValidationError

from bq_tagging.config import Settings


class ConfigTests(unittest.TestCase):
    def test_rejects_invalid_range(self) -> None:
        with self.assertRaises(ValidationError):
            Settings(default_score_threshold=1.1)

    def test_rejects_unknown_direction(self) -> None:
        with self.assertRaises(ValidationError):
            Settings(default_direction="SIDEWAYS")

    def test_env_file_and_process_environment_are_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("LLM_MODEL=from_file\nDEFAULT_TOP_N=7\n", encoding="utf-8")
            with patch.dict(os.environ, {"LLM_MODEL": "from_process"}):
                settings = Settings.load(path)
        self.assertEqual(settings.llm_model, "from_process")
        self.assertEqual(settings.default_top_n, 7)

    def test_llm_extra_body_is_loaded_from_json_env_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                'LLM_EXTRA_BODY={"chat_template_kwargs":{"enable_thinking":false}}\n',
                encoding="utf-8",
            )
            settings = Settings.load(path)
        self.assertEqual(
            settings.llm_extra_body, {"chat_template_kwargs": {"enable_thinking": False}}
        )

    def test_runtime_validation_lists_missing_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "ORACLE_USER"):
            Settings(
                openai_base_url="http://localhost/v1",
                openai_api_key="test",
                llm_model="model",
            ).validate_runtime()

    def test_llm_only_validation_does_not_require_oracle(self) -> None:
        Settings(
            openai_base_url="http://localhost/v1",
            openai_api_key="test",
            llm_model="model",
        ).validate_llm_runtime()


if __name__ == "__main__":
    unittest.main()
