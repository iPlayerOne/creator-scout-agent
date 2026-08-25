"""Persistent run lifecycle and candidate media endpoints."""

from __future__ import annotations

import re

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import FileResponse

from ..auth import require_access, require_read_access
from ..context import context_from
from ..contracts import RunRequest

router = APIRouter(prefix="/api/runs")


@router.post("", status_code=202)
def create_run(
    payload: RunRequest,
    request: Request,
    x_access_code: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, object]:
    context = context_from(request)
    require_access(context.settings, x_access_code)
    client_ip = request.client.host if request.client else "unknown"
    return context.runs.start(payload, client_ip=client_ip, idempotency_key=idempotency_key)


@router.get("/latest")
def get_latest_run(
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    client_host = request.client.host if request.client else "unknown"
    require_read_access(context.settings, x_access_code, client_host)
    return context.runs.latest()


@router.get("/{job_id}")
def get_run(
    job_id: str,
    request: Request,
    x_access_code: str | None = Header(default=None),
) -> dict[str, object]:
    context = context_from(request)
    client_host = request.client.host if request.client else "unknown"
    require_read_access(context.settings, x_access_code, client_host)
    return context.runs.get(job_id)


@router.post("/{job_id}/retry", status_code=202)
def retry_run(
    job_id: str,
    request: Request,
    x_access_code: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, object]:
    context = context_from(request)
    require_access(context.settings, x_access_code)
    client_ip = request.client.host if request.client else "unknown"
    return context.runs.retry(job_id, client_ip=client_ip, idempotency_key=idempotency_key)


@router.get("/{job_id}/media/{media_key}")
def run_media(job_id: str, media_key: str, request: Request) -> FileResponse:
    if not re.fullmatch(r"[a-f0-9]{12}", job_id):
        raise HTTPException(404)
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", media_key):
        raise HTTPException(404)
    path = context_from(request).settings.web_cache_dir / "contact_sheets" / f"{media_key}.jpg"
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/jpeg")
