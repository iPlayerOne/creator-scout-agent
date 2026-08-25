"""Small value normalizers shared by external platform adapters."""

from __future__ import annotations

from typing import Any


def optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
