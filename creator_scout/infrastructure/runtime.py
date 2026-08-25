"""Small runtime helpers shared by the CLI and provider adapters."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen


class HTTPJSONError(RuntimeError):
    """Safe HTTP error that keeps provider details without leaking request URLs."""

    def __init__(self, code: int, reason: str, detail: str = "") -> None:
        self.code = code
        self.reason = reason
        self.detail = detail
        message = f"HTTP {code}: {reason}"
        if detail:
            message += f" — {detail}"
        super().__init__(message)


def _redact_provider_detail(value: str) -> str:
    return re.sub(
        r"(?:sk-[A-Za-z0-9_-]{12,}|apify_api_[A-Za-z0-9_-]{12,})",
        "[REDACTED]",
        value,
    )


def _http_error_detail(error: HTTPError) -> str:
    """Extract a short provider message; never include the URL or credentials."""
    try:
        raw = error.read(16_384).decode("utf-8", errors="replace")
    except Exception:
        return ""
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return _redact_provider_detail(" ".join(raw.split())[:500])
    if not isinstance(payload, dict):
        return ""
    error_payload = payload.get("error")
    if isinstance(error_payload, dict):
        error_type = str(error_payload.get("type") or "").strip()
        message = str(error_payload.get("message") or "").strip()
        detail = ": ".join(part for part in (error_type, message) if part)[:500]
    else:
        detail = str(payload.get("message") or "").strip()[:500]
    return _redact_provider_detail(detail)


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def atomic_write_text(
    path: Path,
    content: str,
    *,
    encoding: str = "utf-8",
) -> None:
    """Replace a complete text artifact so interrupted writes stay invisible."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
    temporary.write_text(content, encoding=encoding)
    temporary.replace(path)


def atomic_write_bytes(path: Path, content: bytes) -> None:
    """Binary counterpart used for generated media artifacts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f"{path.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 180,
) -> Any:
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(url, data=payload, method=method)
    request.add_header("Accept", "application/json")
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urlopen(request, timeout=timeout) as response:  # nosec B310: URL is configurable by design
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        raise HTTPJSONError(
            code=error.code,
            reason=str(error.reason or "request failed"),
            detail=_http_error_detail(error),
        ) from error


def http_text(url: str, timeout: int = 30) -> str:
    request = Request(url, headers={"User-Agent": "CreatorScoutAgent/1.0"})
    with urlopen(request, timeout=timeout) as response:  # nosec B310: public sheet URL is explicit input
        return response.read().decode("utf-8-sig")
