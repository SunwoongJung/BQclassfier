from __future__ import annotations

import unittest

from webapp.compare import compare, settings_diff


def row(chunk_id, a_keys=None, b_keys=None, a=True, b=True):
    return {
        "CHUNK_ID": chunk_id,
        "A_STATUS": "TAGGED" if a else None,
        "A_KEYS": a_keys,
        "A_CALLS": 3 if a else None,
        "A_MS": 100 if a else None,
        "B_STATUS": "TAGGED" if b else None,
        "B_KEYS": b_keys,
        "B_CALLS": 5 if b else None,
        "B_MS": 200 if b else None,
        "TEXT_PREVIEW": "원문",
    }


class AgreementTests(unittest.TestCase):
    def test_same_keys_agree(self) -> None:
        result = compare([row("K1", "C07", "C07")])
        self.assertEqual(result.agreed, 1)
        self.assertEqual(result.disagreed, 0)
        self.assertEqual(result.agreement_rate, 1.0)

    def test_different_keys_disagree(self) -> None:
        result = compare([row("K1", "C07", "B01")])
        self.assertEqual(result.disagreed, 1)
        self.assertEqual(result.agreement_rate, 0.0)

    def test_agreement_rate_over_common_chunks(self) -> None:
        result = compare(
            [row("K1", "C07", "C07"), row("K2", "C07", "B01"), row("K3", "B01", "B01")]
        )
        self.assertEqual(result.common, 3)
        self.assertEqual(result.agreement_rate, round(2 / 3, 4))

    def test_untagged_on_both_sides_counts_as_agreement(self) -> None:
        result = compare([row("K1", None, None)])
        self.assertEqual(result.agreed, 1)

    def test_whitespace_does_not_create_a_false_difference(self) -> None:
        result = compare([row("K1", "C07 ", " C07")])
        self.assertEqual(result.agreed, 1)


class PopulationTests(unittest.TestCase):
    def test_chunk_missing_from_one_run_is_flagged(self) -> None:
        result = compare([row("K1", "C07", "C07"), row("K2", "B01", b=False)])
        self.assertEqual(result.only_a, 1)
        self.assertFalse(result.same_population)
        # 공통 청크에 대해서만 일치율을 낸다.
        self.assertEqual(result.common, 1)
        self.assertEqual(result.agreement_rate, 1.0)

    def test_same_population_when_every_chunk_is_in_both(self) -> None:
        result = compare([row("K1", "C07", "C07"), row("K2", "B01", "B01")])
        self.assertTrue(result.same_population)

    def test_empty_comparison_does_not_divide_by_zero(self) -> None:
        result = compare([])
        self.assertEqual(result.agreement_rate, 0.0)
        self.assertTrue(result.same_population)


class OrderingTests(unittest.TestCase):
    def test_disagreements_come_first(self) -> None:
        result = compare(
            [
                row("K1", "C07", "C07"),
                row("K2", "C07", "B01"),
                row("K3", "B01", b=False),
                row("K4", "C07", "C07"),
            ]
        )
        self.assertEqual([r["verdict"] for r in result.rows][:2], ["불일치", "A만"])
        self.assertEqual(result.rows[0]["chunk_id"], "K2")


class SettingsDiffTests(unittest.TestCase):
    def test_marks_which_settings_differ(self) -> None:
        a = {"DIRECTION": "FORWARD", "SCORE_THRESHOLD": 0.5, "TOP_N": 5, "PROMPT_TEXT": "x"}
        b = {"DIRECTION": "BACKWARD", "SCORE_THRESHOLD": 0.5, "TOP_N": 5, "PROMPT_TEXT": "x"}
        by_label = {item["label"]: item for item in settings_diff(a, b)}
        self.assertFalse(by_label["방향"]["same"])
        self.assertTrue(by_label["기준 점수"]["same"])
        self.assertTrue(by_label["프롬프트"]["truncate"])


if __name__ == "__main__":
    unittest.main()
