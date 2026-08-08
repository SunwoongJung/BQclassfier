from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bq_tagging.hierarchy import (
    HierarchyError,
    build_hierarchy,
    cache_exists,
    load_hierarchy,
    save_hierarchy,
)


def sample_rows():
    # 제품 가지는 4단계, 회사 가지는 2단계에서 끝난다(깊이 불균일).
    return [
        ("C", None, "제품"),
        ("C07", "C", "memory solution"),
        ("C0701", "C07", "DRAM"),
        ("C070101", "C0701", "DDR5"),
        ("B", None, "회사"),
        ("B01", "B", "고객"),
    ]


class HierarchyTests(unittest.TestCase):
    def test_levels_paths_and_terminals(self) -> None:
        h = build_hierarchy(sample_rows(), source_table="PRTL_BQDOMAIN")
        self.assertEqual(h.max_level, 4)
        self.assertEqual(h.nodes["C070101"].level, 4)
        self.assertEqual(h.nodes["C070101"].name_path, "제품 > memory solution > DRAM > DDR5")
        self.assertTrue(h.nodes["C070101"].terminal)
        self.assertFalse(h.nodes["C0701"].terminal)
        self.assertTrue(h.nodes["B01"].terminal)
        self.assertEqual(h.level_counts(), {1: 2, 2: 2, 3: 1, 4: 1})

    def test_children_and_parents(self) -> None:
        h = build_hierarchy(sample_rows())
        self.assertEqual([n.key for n in h.children_of(["C"])], ["C07"])
        self.assertEqual([n.key for n in h.parents_of(["C070101"])], ["C0701"])
        self.assertEqual(h.ancestors_of("C070101"), ["C0701", "C07", "C"])

    def test_terminals_at_level_finds_shallow_branch_ends(self) -> None:
        h = build_hierarchy(sample_rows())
        self.assertEqual([n.key for n in h.terminals_at_level(2)], ["B01"])

    def test_orphan_parent_is_rejected(self) -> None:
        with self.assertRaisesRegex(HierarchyError, "orphan"):
            build_hierarchy([("C07", "C", "memory solution")])

    def test_duplicate_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(HierarchyError, "duplicate"):
            build_hierarchy([("C", None, "제품"), ("C", None, "제품2")])

    def test_self_parent_is_rejected(self) -> None:
        with self.assertRaisesRegex(HierarchyError, "own parent"):
            build_hierarchy([("C", "C", "제품")])

    def test_cycle_is_rejected(self) -> None:
        with self.assertRaisesRegex(HierarchyError, "cycle|orphan"):
            build_hierarchy([("A", "B", "a"), ("B", "A", "b")])

    def test_depth_limit_is_enforced(self) -> None:
        with self.assertRaisesRegex(HierarchyError, "maximum depth"):
            build_hierarchy(sample_rows(), max_level=2)

    def test_round_trip_through_cache(self) -> None:
        h = build_hierarchy(sample_rows(), source_table="PRTL_BQDOMAIN")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sub" / "hierarchy.json"
            self.assertFalse(cache_exists(path))
            save_hierarchy(h, path)
            self.assertTrue(cache_exists(path))
            loaded = load_hierarchy(path)
        self.assertEqual(loaded.source_table, "PRTL_BQDOMAIN")
        self.assertEqual(loaded.max_level, 4)
        self.assertEqual(loaded.nodes.keys(), h.nodes.keys())
        self.assertEqual(loaded.nodes["C070101"].name_path, h.nodes["C070101"].name_path)


if __name__ == "__main__":
    unittest.main()
