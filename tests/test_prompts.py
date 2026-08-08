from __future__ import annotations

import unittest

from bq_tagging.hierarchy import build_hierarchy
from bq_tagging.models import BACKWARD, FORWARD
from bq_tagging.prompts import (
    PromptError,
    default_template,
    placeholders,
    render,
    validate_template,
)


NODES = build_hierarchy(
    [("C", None, "제품"), ("C07", "C", "memory solution")]
).at_level(2)


class TemplateValidationTests(unittest.TestCase):
    def test_shipped_default_is_valid(self) -> None:
        validate_template(default_template())
        self.assertIn("candidates", placeholders(default_template()))

    def test_empty_template_is_rejected(self) -> None:
        with self.assertRaisesRegex(PromptError, "비어"):
            validate_template("   ")

    def test_missing_required_placeholder_is_rejected(self) -> None:
        with self.assertRaisesRegex(PromptError, r"\$chunk"):
            validate_template("candidates=$candidates top=$top_n")

    def test_unknown_placeholder_is_rejected(self) -> None:
        with self.assertRaisesRegex(PromptError, r"\$colour"):
            validate_template("$candidates $chunk $top_n $colour")

    def test_optional_placeholders_may_be_omitted(self) -> None:
        validate_template("$candidates $chunk $top_n")


class RenderTests(unittest.TestCase):
    def test_render_fills_hierarchy_and_chunk(self) -> None:
        out = render(
            "c=$candidates | k=$chunk | n=$top_n | l=$level | d=$direction",
            nodes=NODES,
            chunk_text="원문",
            top_n=5,
            level=2,
            direction=BACKWARD,
        )
        self.assertIn('"nm": "memory solution"', out)
        self.assertIn("제품 > memory solution", out)
        self.assertIn("k=원문", out)
        self.assertIn("d=bottom-up", out)

    def test_top_n_never_exceeds_candidate_count(self) -> None:
        out = render(
            "$candidates $chunk n=$top_n",
            nodes=NODES,
            chunk_text="원문",
            top_n=5,
            level=2,
            direction=FORWARD,
        )
        self.assertIn("n=1", out)

    def test_json_braces_in_template_survive_rendering(self) -> None:
        # 기본 템플릿에는 JSON 예시가 들어 있어 중괄호가 그대로 남아야 한다.
        out = render(
            default_template(),
            nodes=NODES,
            chunk_text="원문",
            top_n=3,
            level=2,
            direction=FORWARD,
        )
        self.assertIn('{"results":[{"bqdomain_key"', out)


if __name__ == "__main__":
    unittest.main()
