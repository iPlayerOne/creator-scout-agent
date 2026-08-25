"""Read-only results plus human review and benchmark endpoints."""

from __future__ import annotations

import re

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse

from ..auth import require_access, require_read_access
from ..context import context_from
from ..contracts import BenchmarkLabelRequest, FeedbackRequest

router = APIRouter(prefix="/api")


@router.get("/showcase")
def showcase(request: Request) -> dict[str, object]:
    return context_from(request).review.showcase()


@router.get("/model-comparison/latest")
def latest_model_comparison(
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    client_host = request.client.host if request.client else "unknown"
    require_read_access(context.settings, x_access_code, client_host)
    return context.review.latest_model_comparison()


@router.get("/model-comparison/latest/benchmark")
def model_comparison_benchmark(
    annotator_id: str,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    client_host = request.client.host if request.client else "unknown"
    require_read_access(context.settings, x_access_code, client_host)
    return context.review.model_comparison_benchmark(annotator_id)


@router.post("/model-comparison/labels")
def save_model_comparison_label(
    payload: BenchmarkLabelRequest,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    client_host = request.client.host if request.client else "unknown"
    require_read_access(context.settings, x_access_code, client_host)
    return context.review.save_model_comparison_label(payload)


@router.get("/model-comparison/media/{media_key}")
def model_comparison_media(media_key: str, request: Request) -> FileResponse:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", media_key):
        raise HTTPException(404)
    path = context_from(request).settings.web_cache_dir / "contact_sheets" / f"{media_key}.jpg"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg")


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
