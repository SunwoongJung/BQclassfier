from __future__ import annotations

import unittest

from bq_tagging.models import BQNode
from bq_tagging.prompts import SYSTEM_PROMPT, intermediate_prompt, leaf_prompt


class PromptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.node = BQNode("A", None, "Area", depth=1, path=("Area",))

    def test_intermediate_prompt_requires_normalized_score(self) -> None:
        prompt = intermediate_prompt("text", [self.node])
        self.assertIn("0.0 to 1.0 inclusive", SYSTEM_PROMPT)
        self.assertIn("0.0 to 1.0 inclusive", prompt)
        self.assertIn("Never use a 1-5, 1-10, or percentage scale", prompt)

    def test_leaf_prompt_requires_normalized_score(self) -> None:
        prompt = leaf_prompt("text", self.node)
        self.assertIn("0.0 to 1.0 inclusive", prompt)
        self.assertIn("Never use a 1-5, 1-10, or percentage scale", prompt)


if __name__ == "__main__":
    unittest.main()
