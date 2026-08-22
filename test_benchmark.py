import csv
import json
import tempfile
import unittest
from pathlib import Path

from creator_scout.benchmark.service import BenchmarkRepository, benchmark_summary, build_benchmark_pool, new_label


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.output = Path(self.temp.name) / "run"
        self.output.mkdir()
        cards = []
        discovery = []
        results = []
        for index, score in enumerate([95, 85, 70, 62, -1, -1], start=1):
            username = f"creator_{index}"
            url = f"https://www.instagram.com/{username}/"
            cards.append({
                "profile": {
                    "username": username,
                    "url": url,
                    "platform": "instagram",
                    "bio": f"Profile {index}",
                    "followers": index * 1000,
                    "latest_posts": [{"caption": f"Post {index}", "url": f"https://example.com/{index}"}],
                },
                "card": {"account_type": "creator" if score >= 0 else "business"},
            })
            discovery.append({
                "identity": username,
                "platform": "instagram",
                "handle": username,
                "fit_score": "" if score < 0 else score,
                "rejection_reason": "business" if score < 0 else "",
            })
            if index <= 2:
                results.append({"profile_url": url, "handle": f"@{username}", "fit_score": score})
        (self.output / "candidate_cards.json").write_text(json.dumps(cards), encoding="utf-8")
        for filename, rows in (("discovery_raw.csv", discovery), ("results.csv", results)):
            with (self.output / filename).open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)

    def tearDown(self):
        self.temp.cleanup()

    def test_pool_contains_selected_boundary_and_rejected_without_random_order_drift(self):
        first = build_benchmark_pool(self.output)
        second = build_benchmark_pool(self.output)
        self.assertEqual([item["item_id"] for item in first["items"]], [item["item_id"] for item in second["items"]])
        self.assertEqual(first["counts"], {"selected": 2, "boundary": 2, "rejected": 2})

    def test_metrics_are_based_on_blind_human_relevance(self):
        pool = build_benchmark_pool(self.output)
        repository = BenchmarkRepository(Path(self.temp.name) / "benchmark.sqlite3")
        relevance_by_rank = {1: 3, 2: 0, 3: 2, 4: 0}
        for item in pool["items"]:
            relevance = relevance_by_rank.get(item["model_rank"], 0)
            repository.save(new_label(
                run_id="run",
                dataset_version=pool["dataset_version"],
                item_id=item["item_id"],
                annotator_id="reviewer-1",
                relevance=relevance,
                visual_fit=3 if relevance >= 2 else 1,
                content_fit=3 if relevance >= 2 else 1,
                audience_fit=3 if relevance >= 2 else 1,
                product_fit="yes" if relevance >= 2 else "no",
                reject_reason="none" if relevance >= 2 else "wrong_content",
                note="",
            ))
        summary = benchmark_summary(pool, repository.labels("run", pool["dataset_version"]))
        metrics = summary["annotators"]["reviewer-1"]
        self.assertTrue(metrics["complete"])
        self.assertEqual(metrics["relevant_total"], 2)
        self.assertGreater(metrics["precision_at_5"], 0)
        self.assertGreater(metrics["ndcg_at_5"], 0)


if __name__ == "__main__":
    unittest.main()
