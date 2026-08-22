"""Dashboard access-code boundary."""

from __future__ import annotations

import hmac

from fastapi import HTTPException

from .settings import DashboardSettings


def require_access(settings: DashboardSettings, code: str | None) -> None:
    if settings.allow_unprotected:
        return
    if not settings.access_code:
        raise HTTPException(503, "Тестовые запуски пока отключены администратором.")
    if not code or not hmac.compare_digest(code, settings.access_code):
        raise HTTPException(403, "Неверный код доступа.")
