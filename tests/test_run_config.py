from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bq_tagging.config import Settings
from bq_tagging.run_config import RunConfig, defaults_from, load, save


def env_defaults() -> Settings:
    return Settings(
        default_direction="FORWARD",
        default_score_threshold=0.65,
        default_top_n=3,
        default_max_candidates_per_call=40,
        llm_model="my-model",
    )


class DefaultsTests(unittest.TestCase):
    def test_first_use_falls_back_to_env_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config = load(env_defaults(), Path(directory) / "missing.json")
        self.assertEqual(config.direction, "FORWARD")
        self.assertEqual(config.score_threshold, 0.65)
        self.assertEqual(config.top_n, 3)
        self.assertEqual(config.max_candidates_per_call, 40)
        self.assertIsNone(config.limit)


class PersistenceTests(unittest.TestCase):
    def test_saved_values_survive_a_reload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "run_settings.json"
            save(
                RunConfig(
                    direction="BACKWARD",
                    score_threshold=0.4,
                    top_n=7,
                    max_candidates_per_call=0,
                    regenerate_hierarchy=True,
                    limit=250,
                    chunk_id="CHUNK_1",
                ),
                path,
            )
            reloaded = load(env_defaults(), path)
        self.assertEqual(reloaded.direction, "BACKWARD")
        self.assertEqual(reloaded.score_threshold, 0.4)
        self.assertEqual(reloaded.top_n, 7)
        self.assertTrue(reloaded.regenerate_hierarchy)
        self.assertEqual(reloaded.limit, 250)
        self.assertEqual(reloaded.chunk_id, "CHUNK_1")

    def test_partial_file_keeps_env_defaults_for_the_rest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run_settings.json"
            path.write_text(json.dumps({"top_n": 9}), encoding="utf-8")
            config = load(env_defaults(), path)
        self.assertEqual(config.top_n, 9)
        self.assertEqual(config.direction, "FORWARD")
        self.assertEqual(config.score_threshold, 0.65)

    def test_unknown_keys_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run_settings.json"
            path.write_text(json.dumps({"top_n": 2, "colour": "red"}), encoding="utf-8")
            config = load(env_defaults(), path)
        self.assertEqual(config.top_n, 2)
        self.assertFalse(hasattr(config, "colour"))

    def test_corrupt_file_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run_settings.json"
            path.write_text("{ not json", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "잘못된 실행 설정"):
                load(env_defaults(), path)


class ValidationTests(unittest.TestCase):
    def test_bad_direction_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "방향"):
            RunConfig(direction="UP").validate()

    def test_threshold_range_is_enforced(self) -> None:
        with self.assertRaisesRegex(ValueError, "기준 점수"):
            RunConfig(score_threshold=1.5).validate()

    def test_top_n_must_be_positive(self) -> None:
        with self.assertRaisesRegex(ValueError, "상위 N"):
            RunConfig(top_n=0).validate()

    def test_saving_an_invalid_config_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run_settings.json"
            with self.assertRaises(ValueError):
                save(RunConfig(top_n=0), path)
            self.assertFalse(path.exists())


class ConversionTests(unittest.TestCase):
    def test_run_settings_carry_model_and_prompt(self) -> None:
        run = defaults_from(env_defaults()).to_run_settings(env_defaults(), "$candidates $chunk $top_n")
        self.assertEqual(run.llm_model, "my-model")
        self.assertEqual(run.prompt_text, "$candidates $chunk $top_n")
        self.assertEqual(run.top_n, 3)
        run.validate()


if __name__ == "__main__":
    unittest.main()
