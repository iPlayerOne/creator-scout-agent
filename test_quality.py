import unittest

from creator_scout.core.domain import Profile
from creator_scout.ranking.eligibility import campaign_eligibility
from creator_scout.ranking.evidence import build_evidence_items, evidence_source_hash
from creator_scout.ranking.matching import CandidateMatcher
from creator_scout.ranking.scoring import deterministic_candidate_score, reproduce_score
from creator_scout.runs.artifacts import run_quality_gate


class DeterministicQualityTests(unittest.TestCase):
    def test_generic_match_labels_are_replaced_with_specific_card_traits(self):
        signals = CandidateMatcher._specific_signals(
            {
                "visual_style": ["минималистичная лента"],
                "palette": ["нейтральные бежевые оттенки"],
                "shot_style": ["образ в полный рост"],
                "content_formats": ["короткие примерки"],
            },
            ["fashion", "lifestyle", "reels/posts"],
        )
        self.assertNotIn("fashion", signals)
        self.assertIn("визуал: минималистичная лента", signals)
        self.assertIn("палитра: нейтральные бежевые оттенки", signals)

    def test_clear_english_language_mismatch_is_rejected_before_matching(self):
        profile = Profile(
            "english_creator",
            "https://instagram.com/english_creator",
            bio="Fashion creator based in Miami. Daily outfit ideas and styling tips.",
            latest_posts=[{"caption": "Five summer outfits and a denim styling guide"}],
        )
        decision = campaign_eligibility(
            profile,
            {"language_signals": ["English"], "geography_signals": ["Miami, USA"]},
            target_languages="ru",
            target_geography="Russia, Kazakhstan, Belarus",
        )
        self.assertFalse(decision.eligible)
        self.assertEqual(decision.language, "mismatch")

    def test_unknown_geography_does_not_discard_russian_creator(self):
        profile = Profile(
            "creator",
            "https://instagram.com/creator",
            bio="Показываю повседневные образы и собираю капсульный гардероб",
        )
        decision = campaign_eligibility(
            profile,
            {"language_signals": ["ru"], "geography_signals": ["UNKNOWN"]},
            target_languages="ru",
            target_geography="Russia, Kazakhstan, Belarus",
        )
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.language, "confirmed")
        self.assertEqual(decision.geography, "unknown")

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

    def test_one_available_component_cannot_become_a_perfect_match(self):
        result = deterministic_candidate_score(
            {"visual": 0, "content": 100, "tone": 0, "audience": 0},
            product_fit="confirmed",
            candidate_confidence=0.4,
            judge_confidence=0.4,
            evidence_count=1,
            available_components={"content"},
        )
        self.assertEqual(result["score_breakdown"]["pre_product_gate"], 100.0)
        self.assertEqual(result["score_breakdown"]["data_coverage_cap"], 64.0)
        self.assertEqual(result["fit_score"], 64.0)
        self.assertEqual(reproduce_score(result["score_breakdown"]), 64.0)

    def test_visual_and_content_evidence_remove_the_coverage_cap(self):
        result = deterministic_candidate_score(
            {"visual": 90, "content": 80},
            product_fit="confirmed",
            candidate_confidence=0.8,
            judge_confidence=0.8,
            evidence_count=2,
            available_components={"visual", "content"},
        )
        self.assertEqual(result["score_breakdown"]["data_coverage_cap"], 100.0)
        self.assertGreater(result["fit_score"], 65.0)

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

    def test_live_run_with_zero_finalists_is_explicitly_degraded(self):
        gate = run_quality_gate(
            mode="live",
            skip_discovery=False,
            no_vision=False,
            min_results=3,
            finalist_count=0,
            portrait_analysis_mode="llm",
            evaluation_unavailable=0,
            missing_visual_evidence=0,
            incomplete_finalists=0,
        )
        self.assertEqual(gate["status"], "degraded")
        self.assertIn("insufficient_finalists", gate["reasons"])

    def test_reference_only_refresh_does_not_require_finalists(self):
        gate = run_quality_gate(
            mode="live",
            skip_discovery=True,
            no_vision=False,
            min_results=3,
            finalist_count=0,
            portrait_analysis_mode="llm",
            evaluation_unavailable=0,
            missing_visual_evidence=0,
            incomplete_finalists=0,
        )
        self.assertEqual(gate["status"], "passed")
        self.assertEqual(gate["scope"], "reference_analysis")

    def test_incomplete_finalist_degrades_full_run(self):
        gate = run_quality_gate(
            mode="live",
            skip_discovery=False,
            no_vision=False,
            min_results=3,
            finalist_count=3,
            portrait_analysis_mode="llm",
            evaluation_unavailable=0,
            missing_visual_evidence=0,
            incomplete_finalists=1,
        )
        self.assertEqual(gate["status"], "degraded")
        self.assertIn("incomplete_finalist_artifacts", gate["reasons"])


if __name__ == "__main__":
    unittest.main()
