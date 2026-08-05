from __future__ import annotations

import unittest

from bq_tagging.bq_tree import BQTreeError, build_bq_tree
from bq_tagging.models import BQDomain


class BQTreeTests(unittest.TestCase):
    def test_builds_tree_and_assigns_path_and_lv1(self) -> None:
        tree = build_bq_tree(
            [
                BQDomain("R", None, "Root"),
                BQDomain("A", "R", "Area"),
                BQDomain("L", "A", "Leaf"),
            ]
        )
        leaf = tree.nodes["L"]
        self.assertEqual(leaf.depth, 3)
        self.assertEqual(leaf.path, ("Root", "Area", "Leaf"))
        self.assertEqual((leaf.lv1_key, leaf.lv1_name), ("R", "Root"))
        self.assertTrue(leaf.is_leaf)

    def test_rejects_duplicate_key(self) -> None:
        with self.assertRaisesRegex(BQTreeError, "duplicate"):
            build_bq_tree([BQDomain("A", None, "One"), BQDomain("A", None, "Two")])

    def test_rejects_orphan(self) -> None:
        with self.assertRaisesRegex(BQTreeError, "orphan"):
            build_bq_tree([BQDomain("A", "MISSING", "Area")])

    def test_rejects_cycle(self) -> None:
        with self.assertRaisesRegex(BQTreeError, "cycle"):
            build_bq_tree([BQDomain("A", "B", "A"), BQDomain("B", "A", "B")])

    def test_rejects_depth_over_limit(self) -> None:
        domains = [BQDomain("1", None, "1")]
        domains.extend(BQDomain(str(i), str(i - 1), str(i)) for i in range(2, 7))
        with self.assertRaisesRegex(BQTreeError, "maximum depth"):
            build_bq_tree(domains, max_depth=5)

    def test_childless_level_four_is_terminal(self) -> None:
        domains = [BQDomain("1", None, "1")]
        domains.extend(BQDomain(str(i), str(i - 1), str(i)) for i in range(2, 5))
        tree = build_bq_tree(domains, max_depth=5)
        self.assertEqual(tree.nodes["4"].depth, 4)
        self.assertTrue(tree.nodes["4"].is_leaf)

    def test_level_five_is_valid_terminal_depth(self) -> None:
        domains = [BQDomain("1", None, "1")]
        domains.extend(BQDomain(str(i), str(i - 1), str(i)) for i in range(2, 6))
        tree = build_bq_tree(domains, max_depth=5)
        self.assertEqual(tree.nodes["5"].depth, 5)
        self.assertTrue(tree.nodes["5"].is_leaf)


if __name__ == "__main__":
    unittest.main()
