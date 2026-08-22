import tempfile
import unittest
from pathlib import Path

from creator_scout.benchmark.feedback import FeedbackRepository


class FeedbackRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repository = FeedbackRepository(Path(self.temp.name) / "feedback.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_latest_decision_is_idempotently_replaced_and_history_is_kept(self):
        common = {
            "run_id": "run-1",
            "profile_url": "https://www.instagram.com/creator/",
            "handle": "creator",
            "rank": 1,
            "fit_score": 81.0,
        }
        self.repository.save(**common, decision="rejected", reason_code="wrong_aesthetic", note="")
        self.repository.save(**common, decision="approved", reason_code="good_fit", note="Проверено")

        latest = self.repository.latest_for_run("run-1")
        self.assertEqual(latest[common["profile_url"]]["decision"], "approved")
        with self.repository._connect() as connection:
            history_count = connection.execute("SELECT count(*) FROM feedback_events").fetchone()[0]
        self.assertEqual(history_count, 2)

    def test_summary_does_not_hide_incomplete_review_coverage(self):
        self.repository.save(
            run_id="run-2",
            profile_url="https://www.instagram.com/creator/",
            handle="creator",
            decision="approved",
            reason_code="good_fit",
            note="",
            rank=1,
            fit_score=90.0,
        )
        summary = self.repository.summary("run-2", k=5)
        self.assertIsNone(summary["precision_at_k"])
        self.assertEqual(summary["precision_lower_bound_at_k"], 0.2)
        self.assertEqual(summary["precision_among_reviewed"], 1.0)
        self.assertEqual(summary["coverage_at_k"], 0.2)
        self.assertFalse(summary["complete"])

    def test_complete_labels_produce_precision_and_ndcg(self):
        for rank, decision in enumerate(["approved", "rejected", "approved"], start=1):
            self.repository.save(
                run_id="run-3",
                profile_url=f"https://example.com/{rank}",
                handle=f"creator-{rank}",
                decision=decision,
                reason_code="good_fit" if decision == "approved" else "wrong_audience",
                note="",
                rank=rank,
                fit_score=100 - rank,
            )
        summary = self.repository.summary("run-3", k=3)
        self.assertEqual(summary["precision_at_k"], 0.667)
        self.assertEqual(summary["ndcg_at_k"], 0.92)
        self.assertTrue(summary["complete"])


if __name__ == "__main__":
    unittest.main()
