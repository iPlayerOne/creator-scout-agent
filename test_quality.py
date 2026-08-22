import unittest

from creator_scout.core.domain import Profile
from creator_scout.ranking.evidence import build_evidence_items, evidence_source_hash
from creator_scout.ranking.scoring import deterministic_candidate_score, reproduce_score


class DeterministicQualityTests(unittest.TestCase):
    def test_score_is_reproducible_and_ignores_external_total(self):
        result = deterministic_candidate_score(
            {"visual": 80, "content": 70, "tone": 60, "audience": 50, "fit_score": 1000},
            product_fit="confirmed",
            candidate_confidence=0.8,
            judge_confidence=0.7,
            evidence_count=2,
        )
        self.assertEqual(result["fit_score"], 68.0)
        self.assertEqual(reproduce_score(result["score_breakdown"]), 68.0)

    def test_uncertain_product_fit_cannot_pass_default_threshold(self):
        result = deterministic_candidate_score(
            {"visual": 100, "content": 100, "tone": 100, "audience": 100},
            product_fit="uncertain",
            candidate_confidence=1,
            judge_confidence=1,
            evidence_count=2,
        )
        self.assertEqual(result["fit_score"], 64.0)

    def test_evidence_uses_only_urls_present_in_profile_data(self):
        profile = Profile(
            "creator",
            "https://www.instagram.com/creator/",
            bio="Показываю повседневные образы",
            latest_posts=[{
                "url": "https://www.instagram.com/reel/ABC123/",
                "caption": "Три образа с жакетом",
                "timestamp": "2026-08-01T10:00:00+00:00",
            }],
        )
        items = build_evidence_items(
            profile,
            facts=["Автор показывает стилизации одежды"],
            post_urls=["https://www.instagram.com/reel/ABC123/", "https://evil.example/fake"],
            confidence=0.8,
            observed_at="2026-08-07T10:00:00+00:00",
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_url"], "https://www.instagram.com/reel/ABC123/")
        self.assertEqual(items[0]["source_excerpt"], "Три образа с жакетом")
        self.assertEqual(
            items[0]["source_sha256"],
            evidence_source_hash(
                items[0]["source_url"],
                items[0]["source_excerpt"],
                items[0]["published_at"],
            ),
        )


if __name__ == "__main__":
    unittest.main()
