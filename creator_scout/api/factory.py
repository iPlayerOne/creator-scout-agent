"""FastAPI composition root."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from ..infrastructure.runtime import load_env_file
from .context import ApiContext, build_context
from .routes import pages, reviews, runs


def create_app(context: ApiContext) -> FastAPI:
    app = FastAPI(title=context.settings.app_name, docs_url=None, redoc_url=None)
    app.state.context = context
    app.mount(
        "/assets",
        StaticFiles(directory=context.settings.web_dir / "assets"),
        name="assets",
    )
    app.include_router(pages.router)
    app.include_router(reviews.router)
    app.include_router(runs.router)
    return app


PROJECT_DIR = Path(__file__).resolve().parents[2]
load_env_file(PROJECT_DIR / ".env")
context = build_context(PROJECT_DIR)
app = create_app(context)
