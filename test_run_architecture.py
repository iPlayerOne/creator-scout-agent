import sqlite3
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from creator_scout.analysis.contracts import ProfileCard
from creator_scout.infrastructure.runtime import HTTPJSONError
from creator_scout.ports.progress import EVENT_PREFIX, ProgressReporter, RunStage, parse_run_event
from creator_scout.runs.contracts import FinalistArtifact
from creator_scout.runs.errors import FailureCategory, classify_exception
from creator_scout.runs.jobs import SCHEMA_VERSION, JobRepository
from creator_scout.runs.lifecycle import ensure_status_transition
from creator_scout.runs.quality import finalist_completeness_issues


class RunEventTests(unittest.TestCase):
    def test_event_round_trip_keeps_machine_stage_separate_from_message(self):
        captured = []
        ProgressReporter(captured.append).emit(
            RunStage.DISCOVERY,
            "любой пользовательский текст",
            processed=2,
            total=5,
            provider="test-provider",
        )
        encoded = EVENT_PREFIX + captured[0].model_dump_json()
        event = parse_run_event(encoded)
        self.assertEqual(event.stage, RunStage.DISCOVERY)
        self.assertEqual(event.message, "любой пользовательский текст")
        self.assertEqual(event.processed, 2)

    def test_invalid_event_is_ignored_as_regular_process_output(self):
        self.assertIsNone(parse_run_event(EVENT_PREFIX + '{"stage":"unknown"}'))


class RunContractTests(unittest.TestCase):
    def test_finalist_completeness_reports_missing_delivery_fields(self):
        issues = finalist_completeness_issues({
            "nearest_reference": "@UNKNOWN",
            "why_fits": "",
            "evidence_items": [],
            "score_breakdown": {},
            "offer_draft": "",
        })
        self.assertEqual(
            issues,
            [
                "missing_reference",
                "missing_fit_explanation",
                "missing_evidence",
                "missing_score_breakdown",
                "missing_offer",
            ],
        )

    def test_profile_card_contract_rejects_invalid_confidence(self):
        with self.assertRaises(ValidationError):
            ProfileCard.model_validate({
                "visual_style": [], "palette": [], "shot_style": [], "editing_style": [],
                "content_formats": [], "tone": [], "topics": [], "audience_signals": [],
                "risks": [], "account_type": "creator", "include_in_portrait": True,
                "exclusion_reason": "", "language_signals": [], "geography_signals": [],
                "product_role": "wearer", "product_role_evidence": [], "summary": "creator",
                "confidence": 2,
            })

    def test_finalist_contract_rejects_impossible_score(self):
        with self.assertRaises(ValidationError):
            FinalistArtifact.model_validate({
                "profile_url": "https://instagram.com/example",
                "handle": "@example",
                "platform": "instagram",
                "fit_score": 101,
                "confidence": 0.8,
                "nearest_reference": "@reference",
                "why_fits": "Совпадает подача",
                "product_fit": "confirmed",
                "match_mode": "llm_semantic",
                "offer_draft": "Здравствуйте",
                "status": "К ручной проверке",
            })


class RunLifecycleTests(unittest.TestCase):
    def test_terminal_job_cannot_be_reopened(self):
        with self.assertRaises(ValueError):
            ensure_status_transition("completed", "running")

    def test_error_taxonomy_distinguishes_retryable_provider_failure(self):
        failure = classify_exception(HTTPJSONError(503, "Unavailable"))
        self.assertEqual(failure.category, FailureCategory.PROVIDER_TRANSIENT)
        self.assertTrue(failure.retryable)

    def test_error_taxonomy_marks_quota_as_non_retryable(self):
        failure = classify_exception(RuntimeError("Apify monthly limit exceeded"))
        self.assertEqual(failure.category, FailureCategory.PROVIDER_QUOTA)
        self.assertFalse(failure.retryable)

    def test_repository_migrates_schema_and_persists_degraded_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            repository = JobRepository(path)
            repository.create(
                job_id="degraded",
                request={},
                request_hash="hash",
                client_ip="test",
            )
            repository.update(
                "degraded",
                status="degraded",
                result={"quality_gate": {"status": "degraded"}},
            )
            restored = JobRepository(path).get("degraded")
            self.assertEqual(restored["status"], "degraded")
            with sqlite3.connect(path) as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(version, SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main()
