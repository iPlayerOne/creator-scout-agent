"""Dashboard shell, static resources, config and health routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from ..context import context_from

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    settings = context_from(request).settings
    origin = str(request.base_url).rstrip("/")
    html = (
        (settings.web_dir / "index.html").read_text(encoding="utf-8")
        .replace("__ORIGIN__", origin)
        .replace("__APP_NAME__", settings.app_name)
        .replace("__APP_DESCRIPTION__", settings.app_description)
        .replace("__SOURCE_LABEL__", settings.default_source_label)
    )
    return HTMLResponse(html)


@router.get("/styles.css")
def styles(request: Request) -> FileResponse:
    return FileResponse(context_from(request).settings.web_dir / "styles.css", media_type="text/css")


@router.get("/app.js")
def javascript(request: Request) -> FileResponse:
    path = context_from(request).settings.web_dir / "app.js"
    return FileResponse(path, media_type="application/javascript")


@router.get("/api-client.js")
def api_client_javascript(request: Request) -> FileResponse:
    path = context_from(request).settings.web_dir / "api-client.js"
    return FileResponse(path, media_type="application/javascript")


@router.get("/{view_name}-view.js")
def view_javascript(view_name: str, request: Request) -> FileResponse:
    if view_name not in {"candidate", "benchmark"}:
        raise HTTPException(status_code=404, detail="Unknown dashboard view")
    path = context_from(request).settings.web_dir / f"{view_name}-view.js"
    return FileResponse(path, media_type="application/javascript")


@router.get("/api/config")
def config(request: Request) -> dict[str, object]:
    settings = context_from(request).settings
    return {
        "custom_runs_enabled": bool(settings.access_code or settings.allow_unprotected),
        "default_source_configured": bool(settings.default_sheet_url),
        "allow_unprotected": settings.allow_unprotected,
        "max_seeds": settings.max_seeds,
        "app_name": settings.app_name,
        "default_source_label": settings.default_source_label,
        "fresh_runs": settings.fresh_runs,
        "cached_test_mode": settings.use_cached_seeds and settings.reuse_cached_candidates,
        "enabled_platforms": [
            item.strip() for item in settings.enabled_platforms.split(",") if item.strip()
        ],
        "benchmark_pool_size": min(settings.candidate_limit, settings.benchmark_pool_size),
    }


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
