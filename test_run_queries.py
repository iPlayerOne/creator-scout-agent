import csv
import json
import tempfile
import unittest
from pathlib import Path

from creator_scout.ranking.scoring import deterministic_candidate_score
from creator_scout.runs.queries import RunQueryError, get_finalist, list_finalists, verify_finalist_score


class ReadOnlyRunQueryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project_dir = Path(self.temp.name)
        self.run_dir = self.project_dir / "output" / "sample"
        self.run_dir.mkdir(parents=True)
        score = deterministic_candidate_score(
            {"visual": 80, "content": 70, "tone": 60, "audience": 50},
            product_fit="confirmed",
            candidate_confidence=0.8,
            judge_confidence=0.7,
            evidence_count=2,
        )
        row = {
            "handle": "@creator",
            "platform": "instagram",
            "profile_url": "https://www.instagram.com/creator/",
            "fit_score": score["fit_score"],
            "confidence": score["confidence"],
            "nearest_reference": "@reference",
            "why_fits": "Shared visual and content signals",
            "product_fit": "confirmed",
            "product_fit_reason": "Creator wears the product",
            "product_role": "wearer",
            "evidence_items": json.dumps([{"source_url": "https://www.instagram.com/reel/ABC/"}]),
            "risks_and_checks": json.dumps(["Verify audience geography"]),
            "score_breakdown": json.dumps(score["score_breakdown"]),
            "status": "К ручной проверке",
        }
        with (self.run_dir / "results.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=row.keys())
            writer.writeheader()
            writer.writerow(row)

    def tearDown(self):
        self.temp.cleanup()

    def test_lists_and_reads_finalist(self):
        listed = list_finalists(self.project_dir, "output/sample")
        self.assertEqual(listed["count"], 1)
        finalist = get_finalist(self.project_dir, "output/sample", "creator")
        self.assertEqual(finalist["handle"], "@creator")
        self.assertEqual(len(finalist["evidence_items"]), 1)

    def test_reproduces_saved_score(self):
        verification = verify_finalist_score(self.project_dir, "output/sample", "@creator")
        self.assertTrue(verification["passed"])
        self.assertEqual(verification["saved_score"], verification["reproduced_score"])

    def test_rejects_paths_outside_project(self):
        with self.assertRaises(RunQueryError):
            list_finalists(self.project_dir, "../outside")

if __name__ == "__main__":
    unittest.main()
