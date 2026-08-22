import tempfile
import unittest
from pathlib import Path

from creator_scout.runs.jobs import JobRepository


class JobRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "jobs.sqlite3"
        self.repository = JobRepository(self.database)

    def tearDown(self):
        self.temp.cleanup()

    def test_job_survives_repository_recreation(self):
        self.repository.create(
            job_id="abc123",
            request={"source_type": "default"},
            request_hash="hash",
            client_ip="127.0.0.1",
            idempotency_key="request-123",
        )
        self.repository.update("abc123", status="running", stage="input", message="Старт")
        self.repository.append_log("abc123", "line")

        restored = JobRepository(self.database).get("abc123")
        self.assertEqual(restored["status"], "running")
        self.assertEqual(restored["log"], ["line"])
        self.assertEqual(restored["request"]["source_type"], "default")

    def test_restart_marks_active_jobs_interrupted(self):
        for job_id in ("queued", "running"):
            self.repository.create(
                job_id=job_id,
                request={},
                request_hash=job_id,
                client_ip="test",
            )
        self.repository.update("running", status="running")
        self.assertEqual(self.repository.mark_active_interrupted(), 2)
        self.assertEqual(self.repository.get("queued")["status"], "interrupted")
        self.assertEqual(self.repository.get("running")["status"], "interrupted")

    def test_idempotency_key_finds_original_job(self):
        self.repository.create(
            job_id="first",
            request={"source_type": "default"},
            request_hash="same-payload",
            client_ip="test",
            idempotency_key="stable-key",
        )
        self.assertEqual(self.repository.by_idempotency_key("stable-key")["id"], "first")

    def test_latest_completed_ignores_newer_failed_job(self):
        self.repository.create(
            job_id="completed",
            request={},
            request_hash="completed",
            client_ip="test",
        )
        self.repository.update("completed", status="completed", result={"candidates": []})
        self.repository.create(
            job_id="failed",
            request={},
            request_hash="failed",
            client_ip="test",
        )
        self.repository.update("failed", status="failed")

        self.assertEqual(self.repository.latest_completed()["id"], "completed")


if __name__ == "__main__":
    unittest.main()
