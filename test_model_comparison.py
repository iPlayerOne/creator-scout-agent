import csv
import json
import tempfile
import unittest
from pathlib import Path

from creator_scout.benchmark.comparison import (
    build_experiment_pool,
    compare_arms,
    experiment_payload,
    markdown_report,
)
from creator_scout.benchmark.service import BenchmarkRepository, new_label


class ModelComparisonTests(unittest.TestCase):
    def test_comparison_requires_human_labels_before_declaring_quality(self):
        baseline = {
            "models": {"profile": "a"}, "scores": {"one": 80.0, "two": 70.0},
            "finalists": ["one", "two"], "usage": {"estimated_usd": 1.0},
            "input_pool": ["one", "two"], "duration_seconds": 10,
        }
        challenger = {
            "models": {"profile": "b"}, "scores": {"one": 75.0, "two": 90.0},
            "finalists": ["two", "one"], "usage": {"estimated_usd": 0.2},
            "input_pool": ["one", "two"], "duration_seconds": 8,
        }
        result = compare_arms(baseline, challenger)
        self.assertTrue(result["same_scored_pool"])
        self.assertTrue(result["same_input_pool"])
        self.assertEqual(result["cost_reduction"], 0.8)
        self.assertEqual(result["top_k_overlap"], 2)
        self.assertEqual(result["quality_status"], "pending_human_labels")
        self.assertIn("does not declare a winner", markdown_report(result))

    def test_pool_mismatch_is_visible(self):
        baseline = {"models": {}, "scores": {"one": 80.0}, "finalists": ["one"], "usage": {}, "input_pool": ["one"]}
        challenger = {"models": {}, "scores": {"two": 80.0}, "finalists": ["two"], "usage": {}, "input_pool": ["two"]}
        result = compare_arms(baseline, challenger)
        self.assertFalse(result["same_scored_pool"])
        self.assertFalse(result["same_input_pool"])
        self.assertEqual(result["common_scored_candidates"], 0)

    @staticmethod
    def _write_arm(root: Path, name: str, scored: list[tuple[str, float]], finalists: list[str]) -> None:
        arm = root / name
        arm.mkdir(parents=True)
        profiles = [
            {"profile": {
                "platform": "instagram", "username": handle,
                "url": f"https://instagram.com/{handle}", "bio": f"Bio {handle}",
                "latest_posts": [{"caption": f"Post {handle}", "url": f"https://instagram.com/p/{handle}"}],
            }}
            for handle in ("a", "b", "c", "d", "e", "f")
        ]
        (arm / "candidate_cards.json").write_text(json.dumps(profiles), encoding="utf-8")
        with (arm / "discovery_raw.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["platform", "identity", "fit_score"])
            writer.writeheader()
            for handle, score in scored:
                writer.writerow({"platform": "instagram", "identity": handle, "fit_score": score})
        with (arm / "results.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=["platform", "handle", "profile_url"])
            writer.writeheader()
            for handle in finalists:
                writer.writerow({
                    "platform": "instagram", "handle": f"@{handle}",
                    "profile_url": f"https://instagram.com/{handle}",
                })

    def test_shared_blind_pool_scores_both_arms_from_one_label_set(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "experiment"
            self._write_arm(root, "baseline", [("a", 90), ("b", 80), ("c", 70), ("d", 60), ("e", 50)], ["a", "b"])
            self._write_arm(root, "challenger", [("c", 90), ("b", 80)], ["c"])
            (root / "comparison.json").write_text(json.dumps({
                "baseline": {"models": {"profile": "gpt-4.1-mini"}},
                "challenger": {"models": {"profile": "gpt-5.6-luna"}},
            }), encoding="utf-8")
            repository = BenchmarkRepository(Path(directory) / "labels.sqlite3")
            pool = build_experiment_pool(root)

            pending = experiment_payload(root, repository, "ivan", image_url=lambda _item: "")
            self.assertEqual(len(pending["items"]), 6)
            self.assertIsNone(pending["summary"])
            self.assertNotIn("identity", pending["items"][0])
            self.assertNotIn("fit_score", pending["items"][0])

            identity_by_item = {item["item_id"]: item["identity"] for item in pool["items"]}
            for item in pool["items"]:
                relevant = identity_by_item[item["item_id"]] in {"instagram:a", "instagram:c"}
                repository.save(new_label(
                    run_id=pool["experiment_id"], dataset_version=pool["dataset_version"],
                    item_id=item["item_id"], annotator_id="ivan", relevance=3 if relevant else 0,
                    visual_fit=3 if relevant else 0, content_fit=3 if relevant else 0,
                    audience_fit=3 if relevant else 0, product_fit="yes" if relevant else "no",
                    reject_reason="none" if relevant else "wrong_product_fit", note="",
                ))

            complete = experiment_payload(root, repository, "ivan", image_url=lambda _item: "")
            self.assertTrue(complete["progress"]["complete"])
            baseline = complete["summary"]["arms"]["baseline"]
            challenger = complete["summary"]["arms"]["challenger"]
            self.assertEqual(baseline["precision_at_5"], 0.4)
            self.assertEqual(baseline["shortlist_precision"], 0.5)
            self.assertEqual(baseline["false_negative_rate"], 0.5)
            self.assertEqual(baseline["prefilter_false_negative_rate"], 0.0)
            self.assertEqual(challenger["precision_at_5"], 0.2)
            self.assertEqual(challenger["shortlist_precision"], 1.0)
            self.assertEqual(challenger["false_negative_rate"], 0.5)
            self.assertEqual(challenger["prefilter_false_negative_rate"], 0.5)


if __name__ == "__main__":
    unittest.main()
