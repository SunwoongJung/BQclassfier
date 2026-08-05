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

    def test_runtime_validation_lists_missing_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "MILVUS_URI"):
            Settings().validate_runtime()


if __name__ == "__main__":
    unittest.main()
