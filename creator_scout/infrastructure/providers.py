"""External provider adapters used by the orchestration layer."""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import quote, urlencode

from ..core.domain import Profile
from .instagram import extract_handle, valid_instagram_handle
from .runtime import http_json


class ApifyProvider:
    """Thin Apify REST adapter; the rest of the pipeline is vendor-neutral."""

    def __init__(self, token: str, actor_id: str = "apify/instagram-profile-scraper") -> None:
        self.token = token
        self.actor_id = actor_id.replace("/", "~")

    def _run_dataset(self, body: dict[str, Any]) -> list[dict[str, Any]]:
        base = "https://api.apify.com/v2"
        start_url = f"{base}/acts/{quote(self.actor_id, safe='~')}/runs?{urlencode({'token': self.token})}"
        started = http_json(start_url, method="POST", body=body, timeout=30)
        run = started.get("data", {}) if isinstance(started, dict) else {}
        run_id = run.get("id")
        dataset_id = run.get("defaultDatasetId")
        if not run_id or not dataset_id:
            raise RuntimeError("Apify did not return run ID or dataset ID")
        deadline = time.monotonic() + 300
        status = run.get("status")
        while status not in {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}:
            if time.monotonic() > deadline:
                raise TimeoutError(f"Apify run {run_id} did not finish within 5 minutes")
            time.sleep(2)
            current = http_json(f"{base}/actor-runs/{run_id}?{urlencode({'token': self.token})}", timeout=30)
            run = current.get("data", {}) if isinstance(current, dict) else {}
            status = run.get("status")
        if status != "SUCCEEDED":
            raise RuntimeError(f"Apify run {run_id} finished with status {status}")
        payload = http_json(
            f"{base}/datasets/{dataset_id}/items?{urlencode({'token': self.token, 'format': 'json'})}",
            timeout=60,
        )
        return payload if isinstance(payload, list) else []

    def profiles(self, handles: list[str]) -> tuple[list[Profile], list[dict[str, str]]]:
        if not handles:
            return [], []
        try:
            records = self._run_dataset({"usernames": handles})
        except Exception as error:
            return [], [{"row": "", "value": ", ".join(handles), "reason": f"Apify error: {error}"}]
        profiles, issues = [], []
        received = set()
        from .profile_mapping import profile_from_record

        for record in records:
            if not isinstance(record, dict):
                continue
            profile = profile_from_record(record, "apify")
            if profile and profile.username not in received:
                profiles.append(profile)
                received.add(profile.username)
        for handle in handles:
            if handle not in received:
                issues.append({"row": "", "value": handle, "reason": "Провайдер не вернул публичную карточку профиля"})
        return profiles, issues


class ApifySearchProvider(ApifyProvider):
    """Apify search actor used for automatic Instagram discovery."""

    def __init__(self, token: str) -> None:
        super().__init__(token, "apify/instagram-search-scraper")

    def users(
        self,
        terms: list[str],
        limit: int = 10,
        round_number: int = 1,
        search_type: str = "user",
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
        cleaned = [re.sub(r"[^\w\s]", "", term, flags=re.UNICODE).strip() for term in terms]
        cleaned = [term for term in cleaned if term]
        if not cleaned:
            return [], [{"row": "", "value": "", "reason": "Портрет не вернул поисковые запросы"}]
        discoveries: list[dict[str, Any]] = []
        issues: list[dict[str, str]] = []
        seen: set[str] = set()
        for term in cleaned[:3]:
            payload = {
                "search": term,
                "searchType": search_type,
                "searchLimit": limit,
                "enhanceUserSearchWithFacebookPage": False,
                "liveSearch": True,
            }
            try:
                records = self._run_dataset(payload)
            except Exception as error:
                issues.append({"row": "", "value": term, "reason": f"Apify search error: {error}"})
                continue
            for rank, item in enumerate(records if isinstance(records, list) else [], start=1):
                handle = extract_handle(str(item.get("url") or "")) if isinstance(item, dict) else None
                owner = item.get("owner") if isinstance(item, dict) and isinstance(item.get("owner"), dict) else {}
                handle = handle or (
                    str(item.get("username") or item.get("ownerUsername") or item.get("owner_username") or owner.get("username") or "").lower()
                    if isinstance(item, dict) else ""
                )
                if valid_instagram_handle(handle or "") and handle not in seen:
                    seen.add(handle)
                    discoveries.append({
                        "handle": handle,
                        "search_query": term,
                        "search_round": round_number,
                        "search_rank": rank,
                        "source": f"apify/instagram-search-scraper:{search_type}",
                    })
        return discoveries, issues
