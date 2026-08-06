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
            Settings(intermediate_threshold=1.1)

    def test_env_file_and_process_environment_are_loaded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text("MILVUS_URI=from_file\nMAX_DFS_DEPTH=4\n", encoding="utf-8")
            with patch.dict(os.environ, {"MILVUS_URI": "from_process"}):
                settings = Settings.load(path)
        self.assertEqual(settings.milvus_uri, "from_process")
        self.assertEqual(settings.max_dfs_depth, 4)

    def test_llm_extra_body_is_loaded_from_json_env_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            path.write_text(
                'LLM_INTERMEDIATE_EXTRA_BODY={"chat_template_kwargs":{"enable_thinking":false}}\n',
                encoding="utf-8",
            )
            settings = Settings.load(path)
        self.assertEqual(
            settings.llm_intermediate_extra_body,
            {"chat_template_kwargs": {"enable_thinking": False}},
        )

    def test_runtime_validation_lists_missing_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "MILVUS_URI"):
            Settings(
                openai_base_url="http://localhost/v1",
                openai_api_key="test",
                llm_model_intermediate="model",
                llm_model_leaf="model",
            ).validate_runtime()

    def test_llm_only_validation_does_not_require_databases(self) -> None:
        Settings(
            openai_base_url="http://localhost/v1",
            openai_api_key="test",
            llm_model_intermediate="model",
            llm_model_leaf="model",
        ).validate_llm_runtime()

    def test_oracle_chunk_mode_does_not_require_milvus(self) -> None:
        Settings(
            oracle_user="user",
            oracle_password="password",
            oracle_dsn="dsn",
            openai_base_url="http://localhost/v1",
            openai_api_key="test",
            llm_model_intermediate="model",
            llm_model_leaf="model",
        ).validate_runtime(require_milvus=False)


if __name__ == "__main__":
    unittest.main()
