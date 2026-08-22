"""Persistent human decisions used to evaluate and improve ranking quality."""

from __future__ import annotations

import math
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VALID_DECISIONS = {"approved", "rejected"}
VALID_REASONS = {
    "good_fit",
    "wrong_aesthetic",
    "wrong_audience",
    "wrong_product_fit",
    "corporate_or_shop",
    "insufficient_evidence",
    "other",
}


@dataclass(frozen=True)
class FeedbackDecision:
    run_id: str
    profile_url: str
    handle: str
    decision: str
    reason_code: str
    note: str
    rank: int
    fit_score: float
    decided_at: str


class FeedbackRepository:
    """SQLite-backed append-only audit trail plus the latest decision."""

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
                CREATE TABLE IF NOT EXISTS feedback_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    profile_url TEXT NOT NULL,
                    handle TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                    reason_code TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    rank INTEGER NOT NULL,
                    fit_score REAL NOT NULL,
                    decided_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS feedback_latest (
                    run_id TEXT NOT NULL,
                    profile_url TEXT NOT NULL,
                    handle TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                    reason_code TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    rank INTEGER NOT NULL,
                    fit_score REAL NOT NULL,
                    decided_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, profile_url)
                );
                """
            )

    def save(
        self,
        *,
        run_id: str,
        profile_url: str,
        handle: str,
        decision: str,
        reason_code: str,
        note: str,
        rank: int,
        fit_score: float,
    ) -> FeedbackDecision:
        if decision not in VALID_DECISIONS:
            raise ValueError(f"unsupported decision: {decision}")
        if reason_code not in VALID_REASONS:
            raise ValueError(f"unsupported reason: {reason_code}")
        decided_at = datetime.now(timezone.utc).isoformat()
        item = FeedbackDecision(
            run_id=run_id,
            profile_url=profile_url,
            handle=handle,
            decision=decision,
            reason_code=reason_code,
            note=note.strip()[:500],
            rank=rank,
            fit_score=fit_score,
            decided_at=decided_at,
        )
        values = asdict(item)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO feedback_events
                    (run_id, profile_url, handle, decision, reason_code, note, rank, fit_score, decided_at)
                VALUES
                    (:run_id, :profile_url, :handle, :decision, :reason_code, :note, :rank, :fit_score, :decided_at)
                """,
                values,
            )
            connection.execute(
                """
                INSERT INTO feedback_latest
                    (run_id, profile_url, handle, decision, reason_code, note, rank, fit_score, decided_at)
                VALUES
                    (:run_id, :profile_url, :handle, :decision, :reason_code, :note, :rank, :fit_score, :decided_at)
                ON CONFLICT(run_id, profile_url) DO UPDATE SET
                    handle=excluded.handle,
                    decision=excluded.decision,
                    reason_code=excluded.reason_code,
                    note=excluded.note,
                    rank=excluded.rank,
                    fit_score=excluded.fit_score,
                    decided_at=excluded.decided_at
                """,
                values,
            )
        return item

    def latest_for_run(self, run_id: str) -> dict[str, dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM feedback_latest WHERE run_id = ? ORDER BY rank, profile_url",
                (run_id,),
            ).fetchall()
        return {str(row["profile_url"]): dict(row) for row in rows}

    def summary(self, run_id: str, *, k: int = 5) -> dict[str, Any]:
        decisions = list(self.latest_for_run(run_id).values())
        top_k = [item for item in decisions if 1 <= int(item["rank"]) <= k]
        approved = sum(item["decision"] == "approved" for item in top_k)
        reviewed = len(top_k)
        complete = reviewed == k
        relevance_by_rank = {int(item["rank"]): item["decision"] == "approved" for item in top_k}
        dcg = sum(
            (1.0 if relevance_by_rank.get(rank, False) else 0.0) / math.log2(rank + 1)
            for rank in range(1, k + 1)
        )
        ideal_dcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, approved + 1))
        reasons = Counter(str(item["reason_code"]) for item in top_k if item["decision"] == "rejected")
        return {
            "run_id": run_id,
            "k": k,
            "reviewed": reviewed,
            "approved": approved,
            "rejected": reviewed - approved,
            "coverage_at_k": round(reviewed / k, 3),
            "precision_at_k": round(approved / k, 3) if complete else None,
            "precision_lower_bound_at_k": round(approved / k, 3),
            "precision_among_reviewed": round(approved / reviewed, 3) if reviewed else None,
            "ndcg_at_k": round(dcg / ideal_dcg, 3) if complete and ideal_dcg else (0.0 if complete else None),
            "rejection_reasons": dict(reasons),
            "complete": complete,
        }
