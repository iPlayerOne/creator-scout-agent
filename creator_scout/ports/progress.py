"""Provider-neutral progress events crossing application boundaries."""

from __future__ import annotations

import sys
from enum import StrEnum
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

EVENT_PREFIX = "[run-event] "


class RunStage(StrEnum):
    INPUT = "input"
    ENRICHMENT = "enrichment"
    CURATION = "curation"
    PORTRAIT = "portrait"
    DISCOVERY = "discovery"
    MATCHING = "matching"
    OFFERS = "offers"
    EXPORT = "export"


class RunEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: RunStage
    message: str = Field(min_length=1, max_length=500)
    processed: int | None = Field(default=None, ge=0)
    total: int | None = Field(default=None, ge=0)
    provider: str | None = Field(default=None, max_length=80)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ProgressReporter:
    """Small application port; sinks decide whether events go to stderr or tests."""

    def __init__(self, sink: Callable[[RunEvent], None] | None = None) -> None:
        self._sink = sink or (lambda _event: None)

    def emit(
        self,
        stage: RunStage,
        message: str,
        *,
        processed: int | None = None,
        total: int | None = None,
        provider: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._sink(
            RunEvent(
                stage=stage,
                message=message,
                processed=processed,
                total=total,
                provider=provider,
                metadata=metadata or {},
            )
        )


def stderr_progress_reporter(enabled: bool) -> ProgressReporter:
    def write(event: RunEvent) -> None:
        print(EVENT_PREFIX + event.model_dump_json(), file=sys.stderr, flush=True)

    return ProgressReporter(write if enabled else None)


def parse_run_event(line: str) -> RunEvent | None:
    if not line.startswith(EVENT_PREFIX):
        return None
    try:
        return RunEvent.model_validate_json(line.removeprefix(EVENT_PREFIX))
    except ValidationError:
        return None
