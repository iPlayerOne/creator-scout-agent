"""Read-only results plus human review and benchmark endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Header, Request

from ..auth import require_access
from ..context import context_from
from ..contracts import BenchmarkLabelRequest, FeedbackRequest

router = APIRouter(prefix="/api")


@router.get("/showcase")
def showcase(request: Request) -> dict[str, object]:
    return context_from(request).review.showcase()


@router.post("/feedback")
def save_feedback(
    payload: FeedbackRequest,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    require_access(context.settings, x_access_code)
    return context.review.save_feedback(payload)


@router.get("/feedback/{run_id}")
def feedback_summary(
    run_id: str,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    require_access(context.settings, x_access_code)
    return context.review.feedback_summary(run_id)


@router.get("/benchmark/{run_id}")
def get_benchmark(
    run_id: str,
    annotator_id: str,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    require_access(context.settings, x_access_code)
    return context.review.benchmark_payload(run_id, annotator_id)


@router.post("/benchmark/labels")
def save_benchmark_label(
    payload: BenchmarkLabelRequest,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    require_access(context.settings, x_access_code)
    return context.review.save_benchmark_label(payload)
