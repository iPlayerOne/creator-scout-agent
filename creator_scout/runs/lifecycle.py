"""Allowed lifecycle transitions for persistent dashboard runs."""

from __future__ import annotations

from enum import StrEnum


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    DEGRADED = "degraded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


ACTIVE_STATUSES = {JobStatus.QUEUED.value, JobStatus.RUNNING.value}
TERMINAL_STATUSES = {
    JobStatus.COMPLETED.value,
    JobStatus.DEGRADED.value,
    JobStatus.FAILED.value,
    JobStatus.INTERRUPTED.value,
}

_ALLOWED_TRANSITIONS = {
    JobStatus.QUEUED: {
        JobStatus.RUNNING,
        JobStatus.COMPLETED,
        JobStatus.DEGRADED,
        JobStatus.FAILED,
        JobStatus.INTERRUPTED,
    },
    JobStatus.RUNNING: {
        JobStatus.COMPLETED,
        JobStatus.DEGRADED,
        JobStatus.FAILED,
        JobStatus.INTERRUPTED,
    },
    JobStatus.COMPLETED: set(),
    JobStatus.DEGRADED: set(),
    JobStatus.FAILED: set(),
    JobStatus.INTERRUPTED: set(),
}


def ensure_status_transition(current: str, target: str) -> None:
    source = JobStatus(current)
    destination = JobStatus(target)
    if source == destination:
        return
    if destination not in _ALLOWED_TRANSITIONS[source]:
        raise ValueError(f"invalid job status transition: {source.value} -> {destination.value}")
