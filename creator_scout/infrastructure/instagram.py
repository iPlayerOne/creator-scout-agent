"""Instagram link validation, sheet ingestion and search-query helpers."""

from __future__ import annotations

import csv
import re
from collections.abc import Callable
from urllib.parse import urlencode

INSTAGRAM_RESERVED_PATHS = {
    "accounts",
    "about",
    "developer",
    "directory",
    "explore",
    "legal",
    "p",
    "press",
    "privacy",
    "reel",
    "reels",
    "stories",
    "terms",
    "tv",
}


def canonical_instagram_url(username: str) -> str:
    return f"https://www.instagram.com/{username.lower().strip('@')}/"


def valid_instagram_handle(value: str) -> bool:
    """Reject malformed handles and Instagram service paths before API calls."""
    return bool(
        1 <= len(value) <= 30
        and re.fullmatch(r"[a-z0-9._]+", value)
        and value not in INSTAGRAM_RESERVED_PATHS
        and not value.startswith(".")
        and not value.endswith(".")
        and ".." not in value
    )


def extract_handle(value: str) -> str | None:
    value = value.strip()
    match = re.search(r"(?:https?://)?(?:www\.)?instagram\.com/([A-Za-z0-9._]+)/?", value, re.IGNORECASE)
    if match:
        handle = match.group(1).lower()
        return handle if valid_instagram_handle(handle) else None
    match = re.search(r"(?<![\w.+-])@([A-Za-z0-9._]+)\b", value)
    handle = match.group(1).lower() if match else ""
    return handle if valid_instagram_handle(handle) else None


def sheet_csv_url(sheet_url: str, sheet_name: str) -> str:
    match = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", sheet_url)
    if not match:
        raise ValueError("Не удалось извлечь ID из Google Sheets URL.")
    params = urlencode({"tqx": "out:csv", "sheet": sheet_name})
    return f"https://docs.google.com/spreadsheets/d/{match.group(1)}/gviz/tq?{params}"


def load_seed_handles(
    sheet_url: str,
    sheet_name: str,
    fetch_text: Callable[[str], str],
) -> tuple[list[str], list[dict[str, str]]]:
    text = fetch_text(sheet_csv_url(sheet_url, sheet_name))
    rows = list(csv.reader(text.splitlines()))
    accepted: list[str] = []
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for row_number, row in enumerate(rows, start=1):
        joined = " ".join(row).strip()
        if not joined:
            continue
        handle = extract_handle(joined)
        if not handle:
            issues.append({"row": str(row_number), "value": joined, "reason": "Не удалось извлечь Instagram handle"})
            continue
        if handle in seen:
            issues.append({"row": str(row_number), "value": joined, "reason": "Дубликат"})
            continue
        seen.add(handle)
        accepted.append(handle)
    return accepted, issues


def parse_candidate_handles(value: str) -> list[str]:
    """Accept a human-reviewed shortlist without trusting its contents blindly."""
    handles = []
    seen = set()
    for raw in value.split(","):
        handle = extract_handle(raw) or raw.strip().lstrip("@").lower()
        if valid_instagram_handle(handle or "") and handle not in seen:
            seen.add(handle)
            handles.append(handle)
    return handles


def contextualize_search_query(term: str, target_languages: str, target_geography: str) -> str:
    """Add compact language/geography hints without leaking configuration prose."""
    query = term.strip()
    lowered = query.casefold()
    language_values = [item.strip().casefold() for item in re.split(r"[,;]", target_languages) if item.strip()]
    geography_values = [item.strip() for item in re.split(r"[,;]", target_geography) if item.strip()]
    if any(value in {"ru", "rus", "russian", "русский", "рус"} for value in language_values):
        if not re.search(r"[а-яё]", query) and "russian" not in lowered:
            query += " русский"
    primary_geography = geography_values[0] if geography_values else ""
    geography_aliases = {
        "russia": "Россия",
        "russian federation": "Россия",
        "kazakhstan": "Казахстан",
        "belarus": "Беларусь",
    }
    safe_geography = geography_aliases.get(primary_geography.casefold(), primary_geography)
    if safe_geography and len(safe_geography.split()) <= 2 and "market" not in safe_geography.casefold():
        if safe_geography.casefold() not in query.casefold():
            query += f" {safe_geography}"
    return query.strip()
