import unittest
from types import SimpleNamespace

from creator_scout.infrastructure.usage import UsageLedger


class UsageLedgerTests(unittest.TestCase):
    def test_openai_usage_is_aggregated_with_cached_token_price(self):
        ledger = UsageLedger()
        response = SimpleNamespace(
            usage=SimpleNamespace(
                input_tokens=1_000,
                output_tokens=200,
                input_tokens_details=SimpleNamespace(cached_tokens=400),
            )
        )
        ledger.record_openai_success(
            model="gpt-5.6-luna",
            operation="candidate_match",
            response=response,
        )
        snapshot = ledger.snapshot()
        row = snapshot["rows"][0]
        expected = (600 * 0.20 + 400 * 0.02 + 200 * 1.20) / 1_000_000
        self.assertEqual(row["requests"], 1)
        self.assertEqual(row["cached_input_tokens"], 400)
        self.assertAlmostEqual(row["estimated_usd"], expected, places=8)

    def test_apify_prefers_reported_run_cost_and_counts_results(self):
        ledger = UsageLedger()
        ledger.record_apify(
            actor_id="apify~instagram-profile-scraper",
            operation="actor_run",
            status="succeeded",
            result_count=33,
            provider_cost_usd=0.0858,
        )
        snapshot = ledger.snapshot()
        self.assertEqual(snapshot["totals"]["results"], 33)
        self.assertAlmostEqual(snapshot["totals"]["estimated_usd"], 0.0858)
        self.assertFalse(snapshot["rows"][0]["has_estimates"])

    def test_gpt_4o_mini_has_a_versioned_cost_estimate(self):
        ledger = UsageLedger()
        ledger.record_openai_success(
            model="gpt-4o-mini",
            operation="profile_card",
            response=SimpleNamespace(
                usage=SimpleNamespace(
                    input_tokens=1_000,
                    output_tokens=100,
                    input_tokens_details=SimpleNamespace(cached_tokens=0),
                )
            ),
        )
        self.assertAlmostEqual(
            ledger.snapshot()["totals"]["estimated_usd"],
            (1_000 * 0.15 + 100 * 0.60) / 1_000_000,
            places=8,
        )

    def test_failures_are_visible_without_inventing_cost(self):
        ledger = UsageLedger()
        ledger.record_openai_failure(model="gpt-5.6-terra", operation="portrait")
        snapshot = ledger.snapshot()
        self.assertEqual(snapshot["totals"]["failed_requests"], 1)
        self.assertEqual(snapshot["totals"]["estimated_usd"], 0)


if __name__ == "__main__":
    unittest.main()
