"""Persistent state for long-running dashboard pipeline jobs."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ACTIVE_STATUSES = {"queued", "running"}
TERMINAL_STATUSES = {"completed", "failed", "interrupted"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobRepository:
    """SQLite repository keeping job state across API process restarts."""

    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    message TEXT NOT NULL,
                    request_json TEXT NOT NULL,
                    request_hash TEXT NOT NULL,
                    result_json TEXT,
                    log_json TEXT NOT NULL DEFAULT '[]',
                    idempotency_key TEXT UNIQUE,
                    retry_of TEXT,
                    client_ip TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS jobs_status_idx ON jobs(status);
                """
            )

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        item = dict(row)
        item["request"] = json.loads(item.pop("request_json"))
        result_json = item.pop("result_json")
        item["result"] = json.loads(result_json) if result_json else None
        item["log"] = json.loads(item.pop("log_json"))
        return item

    def create(
        self,
        *,
        job_id: str,
        request: dict[str, Any],
        request_hash: str,
        client_ip: str,
        idempotency_key: str | None = None,
        retry_of: str | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs
                    (id, status, stage, message, request_json, request_hash, result_json,
                     log_json, idempotency_key, retry_of, client_ip, created_at, updated_at)
                VALUES (?, 'queued', 'queued', 'Запуск добавлен в очередь', ?, ?, NULL,
                        '[]', ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    json.dumps(request, ensure_ascii=False, sort_keys=True),
                    request_hash,
                    idempotency_key,
                    retry_of,
                    client_ip,
                    now,
                    now,
                ),
            )
        return self.get(job_id) or {}

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._decode(row)

    def latest_completed(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'completed' AND result_json IS NOT NULL
                ORDER BY updated_at DESC
                LIMIT 1
                """
            ).fetchone()
        return self._decode(row)

    def recent_completed(self, limit: int = 20) -> list[dict[str, Any]]:
        bounded_limit = max(1, min(limit, 100))
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM jobs
                WHERE status = 'completed' AND result_json IS NOT NULL
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (bounded_limit,),
            ).fetchall()
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]

    def by_idempotency_key(self, key: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE idempotency_key = ?", (key,)).fetchone()
        return self._decode(row)

    def has_active(self) -> bool:
        with self._connect() as connection:
            row = connection.execute("SELECT 1 FROM jobs WHERE status IN ('queued', 'running') LIMIT 1").fetchone()
        return row is not None

    def update(self, job_id: str, **changes: Any) -> dict[str, Any]:
        allowed = {"status", "stage", "message", "result"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"unsupported job fields: {sorted(unknown)}")
        assignments: list[str] = []
        values: list[Any] = []
        for key, value in changes.items():
            column = "result_json" if key == "result" else key
            assignments.append(f"{column} = ?")
            values.append(json.dumps(value, ensure_ascii=False) if key == "result" else value)
        assignments.append("updated_at = ?")
        values.append(_now_iso())
        values.append(job_id)
        with self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE jobs SET {', '.join(assignments)} WHERE id = ?",
                values,
            )
            if cursor.rowcount != 1:
                raise KeyError(job_id)
        return self.get(job_id) or {}

    def append_log(self, job_id: str, line: str, *, limit: int = 30) -> dict[str, Any]:
        with self._connect() as connection:
            row = connection.execute("SELECT log_json FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            log = (json.loads(row["log_json"]) + [line])[-limit:]
            connection.execute(
                "UPDATE jobs SET log_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(log, ensure_ascii=False), _now_iso(), job_id),
            )
        return self.get(job_id) or {}

    def mark_active_interrupted(self) -> int:
        """Close stale jobs left behind by a process restart."""
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE jobs
                SET status = 'interrupted', stage = 'interrupted',
                    message = 'Запуск прерван перезапуском сервера. Его можно повторить.',
                    updated_at = ?
                WHERE status IN ('queued', 'running')
                """,
                (_now_iso(),),
            )
        return cursor.rowcount
