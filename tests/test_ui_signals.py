from __future__ import annotations

import unittest

from ui.signals import signals, under_tagged


def candidate(**overrides):
    row = {
        "ACCEPTED_YN": "Y",
        "SELECT_SCORE": 0.9,
        "CONFIRM_SCORE": 0.9,
        "REJECT_REASON": None,
        "EVIDENCE_VERIFIED_YN": "Y",
    }
    row.update(overrides)
    return row


class SuspicionSignalTests(unittest.TestCase):
    def test_clean_candidate_raises_no_signal(self) -> None:
        self.assertEqual(signals(candidate()), [])

    def test_unverified_evidence_on_accepted_tag_is_flagged(self) -> None:
        self.assertIn("근거 미검증", signals(candidate(EVIDENCE_VERIFIED_YN="N")))

    def test_unverified_evidence_on_rejected_tag_is_not_flagged(self) -> None:
        # 채택되지 않은 후보의 근거는 결과에 영향이 없으므로 검토 대상이 아니다.
        row = candidate(ACCEPTED_YN="N", EVIDENCE_VERIFIED_YN="N", CONFIRM_SCORE=0.2)
        self.assertNotIn("근거 미검증", signals(row))

    def test_score_near_threshold_is_flagged(self) -> None:
        self.assertIn("점수 경계", signals(candidate(CONFIRM_SCORE=0.55)))
        self.assertNotIn("점수 경계", signals(candidate(CONFIRM_SCORE=0.85)))

    def test_large_gap_between_calls_is_flagged(self) -> None:
        row = candidate(SELECT_SCORE=0.92, CONFIRM_SCORE=0.61)
        self.assertIn("선별↔확정 괴리", signals(row))

    def test_candidate_absent_from_confirmation_is_flagged(self) -> None:
        row = candidate(ACCEPTED_YN="N", CONFIRM_SCORE=None, REJECT_REASON="NOT_RETURNED")
        found = signals(row)
        self.assertIn("확정 누락", found)
        # confirm_score 가 없으므로 점수 기반 신호는 계산하지 않는다.
        self.assertNotIn("점수 경계", found)

    def test_under_tagged_needs_a_strong_selection_and_no_acceptance(self) -> None:
        dropped = [
            candidate(ACCEPTED_YN="N", SELECT_SCORE=0.82, CONFIRM_SCORE=0.3),
            candidate(ACCEPTED_YN="N", SELECT_SCORE=0.61, CONFIRM_SCORE=0.2),
        ]
        self.assertEqual(under_tagged(dropped), 0.82)
        # 하나라도 채택됐으면 과소 태깅이 아니다.
        self.assertIsNone(under_tagged([candidate(), *dropped]))
        # 선별 자체가 약했으면 확정 탓이 아니다.
        weak = [candidate(ACCEPTED_YN="N", SELECT_SCORE=0.4, CONFIRM_SCORE=0.1)]
        self.assertIsNone(under_tagged(weak))

    def test_signals_can_stack(self) -> None:
        row = candidate(SELECT_SCORE=0.95, CONFIRM_SCORE=0.55, EVIDENCE_VERIFIED_YN="N")
        self.assertEqual(
            sorted(signals(row)), sorted(["근거 미검증", "점수 경계", "선별↔확정 괴리"])
        )


if __name__ == "__main__":
    unittest.main()
