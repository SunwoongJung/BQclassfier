from __future__ import annotations

import unittest

from bq_tagging.models import BQLeaf
from bq_tagging.prompts import SYSTEM_PROMPT, confirmation_prompt, selection_prompt


class PromptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.leaf = BQLeaf(
            key="C07",
            name="memory solution",
            lv1_key="C",
            lv1_name="제품",
            name_path="제품 > memory solution",
            description="메모리 사업",
        )

    def test_selection_prompt_requires_normalized_score(self) -> None:
        prompt = selection_prompt("text", [self.leaf], 5)
        self.assertIn("0.0 to 1.0 inclusive", SYSTEM_PROMPT)
        self.assertIn("0.0 to 1.0 inclusive", prompt)
        self.assertIn("Never use a 1-5, 1-10, or percentage scale", prompt)

    def test_selection_prompt_caps_the_returned_count(self) -> None:
        self.assertIn("at most 5 candidates", selection_prompt("text", [self.leaf], 5))

    def test_selection_prompt_carries_the_full_path(self) -> None:
        prompt = selection_prompt("text", [self.leaf], 5)
        self.assertIn("제품 > memory solution", prompt)

    def test_selection_prompt_omits_empty_fields(self) -> None:
        bare = BQLeaf(key="D01", name="기타", name_path="기타")
        prompt = selection_prompt("text", [bare], 5)
        self.assertNotIn('"description"', prompt)
        self.assertNotIn('"business_query"', prompt)

    def test_confirmation_prompt_demands_verbatim_evidence(self) -> None:
        prompt = confirmation_prompt("text", [self.leaf], max_evidence=2, max_evidence_chars=200)
        self.assertIn("verbatim", prompt)
        self.assertIn("at most 2 item(s)", prompt)
        self.assertIn("at most 200 characters", prompt)
        self.assertIn("0.0 to 1.0 inclusive", prompt)


if __name__ == "__main__":
    unittest.main()
