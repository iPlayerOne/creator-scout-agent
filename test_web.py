import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from creator_scout.api.contracts import RunRequest
from creator_scout.api.result_projection import redact_brand_for_public_view
from creator_scout.api.run_service import request_hash
from creator_scout.benchmark.feedback import FeedbackRepository
from creator_scout.benchmark.service import BenchmarkRepository
from creator_scout.runs.jobs import JobRepository

# The application loads local .env at its composition root. Tests explicitly
# disable paid providers before importing it.
os.environ["OPENAI_API_KEY"] = ""
os.environ["APIFY_TOKEN"] = ""
_TEST_STATE = tempfile.TemporaryDirectory()
os.environ["JOB_DB_PATH"] = str(Path(_TEST_STATE.name) / "jobs.sqlite3")
os.environ["FEEDBACK_DB_PATH"] = str(Path(_TEST_STATE.name) / "feedback.sqlite3")
os.environ["BENCHMARK_DB_PATH"] = str(Path(_TEST_STATE.name) / "benchmark.sqlite3")

try:
    from fastapi.testclient import TestClient

    import web_app
except ImportError:  # Allows core tests to run before optional web deps install.
    TestClient = None
    web_app = None


@unittest.skipIf(TestClient is None, "web dependencies are not installed")
class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(web_app.app)

    @contextmanager
    def unprotected_context(self):
        original = web_app.app.state.context
        web_app.app.state.context = replace(
            original,
            settings=replace(original.settings, allow_unprotected=True),
        )
        try:
            yield web_app.app.state.context
        finally:
            web_app.app.state.context = original

    @contextmanager
    def temporary_jobs(self, path: Path):
        service = web_app.context.runs
        original_jobs = service.jobs
        original_runner_jobs = service.runner.repository
        repository = JobRepository(path)
        service.jobs = repository
        service.runner.repository = repository
        service.last_run_by_ip.clear()
        try:
            yield service
        finally:
            service.jobs = original_jobs
            service.runner.repository = original_runner_jobs
            service.last_run_by_ip.clear()

    def test_showcase_contains_verified_candidates(self):
        response = self.client.get("/api/showcase")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertGreaterEqual(payload["stats"]["finalists"], 3)
        self.assertLessEqual(payload["stats"]["finalists"], 5)
        self.assertEqual(len(payload["candidates"]), payload["stats"]["finalists"])
        self.assertEqual(payload["stats"]["input"], 2)
        self.assertIn("Synthetic demo", payload["source_label"])
        self.assertGreater(payload["engagement"]["sample_size"], 0)
        for candidate in payload["candidates"]:
            self.assertTrue(candidate["profile_url"].startswith("https://www.instagram.com/"))
            self.assertTrue(candidate["offer_draft"].strip())
            self.assertNotIn("Demo Fashion Brand", candidate["offer_draft"])
            self.assertIn(candidate["media"]["status"], {"available", "remote_only", "unavailable"})
            self.assertEqual(candidate["completeness"]["status"], "complete")

    def test_rejects_non_google_sheet_before_starting_job(self):
        with self.unprotected_context():
            response = self.client.post(
                "/api/runs",
                json={
                    "source_type": "sheet",
                    "sheet_url": "https://example.com/not-a-sheet",
                    "handles": [],
                    "target_languages": "ru",
                    "target_geography": "Russia",
                },
            )
        self.assertEqual(response.status_code, 400)

    def test_health_and_static_page(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        self.assertIn("default_source_configured", self.client.get("/api/config").json())
        self.assertIn("CreatorScoutApi", self.client.get("/api-client.js").text)
        self.assertIn("CreatorScoutCandidates", self.client.get("/candidate-view.js").text)
        self.assertIn("CreatorScoutBenchmark", self.client.get("/benchmark-view.js").text)
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Creator Scout", page.text)
        self.assertNotIn("Demo Fashion Brand", page.text)
        self.assertIn("Запустить анализ", page.text)
        self.assertLess(page.text.index("api-client.js"), page.text.index("app.js"))
        self.assertLess(page.text.index("app.js"), page.text.index("candidate-view.js"))
        self.assertLess(page.text.index("app.js"), page.text.index("benchmark-view.js"))

    def test_default_source_requires_configuration(self):
        service = web_app.context.runs
        original = service.settings
        service.settings = replace(original, default_sheet_url="")
        try:
            with self.assertRaises(HTTPException) as raised:
                service.validate_request(RunRequest(source_type="default"))
        finally:
            service.settings = original
        self.assertEqual(raised.exception.status_code, 400)

    def test_public_text_redacts_brand_grammatically(self):
        config = web_app.context.settings.projection
        self.assertEqual(
            redact_brand_for_public_view("Привет! Я из команды Demo Fashion Brand.", config),
            "Привет! Я из команды бренда.",
        )
        self.assertEqual(
            redact_brand_for_public_view("Мы Demo Fashion Brand, делаем одежду.", config),
            "Мы представляем бренд, делаем одежду.",
        )
        self.assertEqual(
            redact_brand_for_public_view("Я из Demo Fashion Brand, хочу предложить бартер.", config),
            "Я представляю бренд, хочу предложить бартер.",
        )

    def test_feedback_uses_server_candidate_score(self):
        review = web_app.context.review
        original_feedback = review.feedback
        with tempfile.TemporaryDirectory() as temp_dir:
            review.feedback = FeedbackRepository(Path(temp_dir) / "feedback.sqlite3")
            try:
                with self.unprotected_context():
                    candidate = self.client.get("/api/showcase").json()["candidates"][0]
                    response = self.client.post(
                        "/api/feedback",
                        json={
                            "run_id": "showcase",
                            "profile_url": candidate["profile_url"],
                            "decision": "approved",
                            "reason_code": "good_fit",
                            "note": "Проверено вручную",
                            "fit_score": 0,
                        },
                    )
                    refreshed = self.client.get("/api/showcase").json()["candidates"][0]
            finally:
                review.feedback = original_feedback
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["feedback"]["fit_score"], float(candidate["fit_score"]))
        self.assertEqual(refreshed["feedback"]["decision"], "approved")

    def test_benchmark_is_blind_until_labels_are_complete(self):
        review = web_app.context.review
        original_benchmark = review.benchmark
        with tempfile.TemporaryDirectory() as temp_dir:
            review.benchmark = BenchmarkRepository(Path(temp_dir) / "benchmark.sqlite3")
            try:
                with self.unprotected_context():
                    response = self.client.get("/api/benchmark/showcase?annotator_id=reviewer-1")
                    payload = response.json()
                    item = payload["items"][0]
                    saved = self.client.post(
                        "/api/benchmark/labels",
                        json={
                            "run_id": "showcase",
                            "dataset_version": payload["dataset_version"],
                            "item_id": item["item_id"],
                            "annotator_id": "reviewer-1",
                            "relevance": 2,
                            "visual_fit": 3,
                            "content_fit": 3,
                            "audience_fit": 2,
                            "product_fit": "yes",
                            "reject_reason": "none",
                            "note": "Независимая проверка",
                        },
                    )
            finally:
                review.benchmark = original_benchmark
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["blind"])
        self.assertIsNone(payload["summary"])
        for field in ("fit_score", "model_rank", "model_selected", "model_rejection_reason"):
            self.assertNotIn(field, item)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["progress"]["labelled"], 1)

    def test_idempotency_key_returns_same_job(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            payload = {
                "source_type": "handles",
                "handles": ["creator_one", "creator_two"],
                "sheet_url": "",
                "target_languages": "ru",
                "target_geography": "Russia",
            }
            with self.temporary_jobs(Path(temp_dir) / "jobs.sqlite3") as service:
                with self.unprotected_context(), patch.object(service.executor, "submit") as submit:
                    first = self.client.post("/api/runs", json=payload, headers={"Idempotency-Key": "test-request-001"})
                    second = self.client.post(
                        "/api/runs", json=payload, headers={"Idempotency-Key": "test-request-001"}
                    )
        self.assertEqual(first.status_code, 202)
        self.assertEqual(second.status_code, 202)
        self.assertEqual(first.json()["job_id"], second.json()["job_id"])
        self.assertFalse(first.json()["reused"])
        self.assertTrue(second.json()["reused"])
        submit.assert_called_once()

    def test_latest_run_returns_real_completed_job(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.temporary_jobs(Path(temp_dir) / "jobs.sqlite3") as service:
                service.jobs.create(
                    job_id="abc123def456",
                    request={},
                    request_hash="hash",
                    client_ip="test",
                )
                service.jobs.update(
                    "abc123def456",
                    status="completed",
                    result={"run_kind": "custom", "candidates": []},
                )
                with self.unprotected_context():
                    response = self.client.get("/api/runs/latest")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], "abc123def456")
        self.assertEqual(response.json()["result"]["run_kind"], "custom")

    def test_latest_run_prefers_llm_result_over_newer_fallback(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with self.temporary_jobs(Path(temp_dir) / "jobs.sqlite3") as service:
                for job_id, mode, match_mode in (
                    ("llm123def456", "llm", "llm_semantic"),
                    ("fallback1234", "heuristic_fallback", "heuristic"),
                ):
                    service.jobs.create(
                        job_id=job_id,
                        request={},
                        request_hash=job_id,
                        client_ip="test",
                    )
                    service.jobs.update(
                        job_id,
                        status="completed",
                        result={
                            "portrait": {"analysis_mode": mode},
                            "candidates": [{"match_mode": match_mode}],
                        },
                    )
                with self.unprotected_context():
                    response = self.client.get("/api/runs/latest")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["id"], "llm123def456")

    def test_failed_job_can_be_retried_idempotently(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            model = RunRequest(
                source_type="handles",
                handles=["creator_one", "creator_two"],
                target_languages="ru",
                target_geography="Russia",
            )
            with self.temporary_jobs(Path(temp_dir) / "jobs.sqlite3") as service:
                service.jobs.create(
                    job_id="failedjob001",
                    request=model.model_dump(),
                    request_hash=request_hash(model),
                    client_ip="test",
                )
                service.jobs.update("failedjob001", status="failed", stage="failed", message="Provider error")
                with self.unprotected_context(), patch.object(service.executor, "submit") as submit:
                    first = self.client.post(
                        "/api/runs/failedjob001/retry",
                        headers={"Idempotency-Key": "retry-request-001"},
                    )
                    second = self.client.post(
                        "/api/runs/failedjob001/retry",
                        headers={"Idempotency-Key": "retry-request-001"},
                    )
        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.json()["job_id"], second.json()["job_id"])
        self.assertEqual(first.json()["retry_of"], "failedjob001")
        self.assertTrue(second.json()["reused"])
        submit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
