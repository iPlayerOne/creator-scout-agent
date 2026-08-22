"""Typed environment configuration for one pipeline run."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _bounded_int(name: str, default: int, lower: int, upper: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    return max(lower, min(upper, value))


@dataclass(frozen=True)
class ScoutSettings:
    openai_api_key: str
    profile_model: str
    judge_model: str
    copy_model: str
    openai_timeout_seconds: float
    brand_name: str
    product_description: str
    product_search_topic: str
    target_language: str
    target_languages: str
    target_geography: str
    enabled_platforms: str
    allowed_product_roles: tuple[str, ...]
    analysis_workers: int
    platform_candidate_limit: int
    reuse_discovered_candidates: bool
    apify_token: str
    youtube_api_key: str
    youtube_relevance_language: str
    youtube_region_code: str
    telegram_api_id: str
    telegram_api_hash: str
    telegram_session_path: str

    @classmethod
    def from_env(cls) -> "ScoutSettings":
        profile_model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip() or "gpt-4.1-mini"
        judge_model = os.getenv("OPENAI_JUDGE_MODEL", "").strip() or profile_model
        copy_model = os.getenv("OPENAI_COPY_MODEL", "").strip() or judge_model
        try:
            timeout = float(os.getenv("OPENAI_TIMEOUT_SECONDS", "45"))
        except ValueError:
            timeout = 45.0
        allowed_roles = tuple(
            role.strip()
            for role in os.getenv("ALLOWED_PRODUCT_ROLES", "wearer,stylist_reviewer").split(",")
            if role.strip()
        )
        return cls(
            openai_api_key=os.getenv("OPENAI_API_KEY", "").strip(),
            profile_model=profile_model,
            judge_model=judge_model,
            copy_model=copy_model,
            openai_timeout_seconds=max(5.0, min(180.0, timeout)),
            brand_name=os.getenv("BRAND_NAME", "Demo Fashion Brand").strip() or "Demo Fashion Brand",
            product_description=os.getenv("PRODUCT_DESCRIPTION", "женская одежда бренда").strip() or "женская одежда бренда",
            product_search_topic=os.getenv("PRODUCT_SEARCH_TOPIC", "женская одежда").strip() or "женская одежда",
            target_language=os.getenv("TARGET_LANGUAGE", "ru").strip() or "ru",
            target_languages=os.getenv("TARGET_LANGUAGES", "").strip(),
            target_geography=os.getenv("TARGET_GEOGRAPHY", "Russia, Kazakhstan, Belarus").strip(),
            enabled_platforms=os.getenv("ENABLED_PLATFORMS", "instagram").strip() or "instagram",
            allowed_product_roles=allowed_roles or ("wearer", "stylist_reviewer"),
            analysis_workers=_bounded_int("ANALYSIS_WORKERS", 3, 1, 4),
            platform_candidate_limit=_bounded_int("PLATFORM_CANDIDATE_LIMIT", 6, 1, 30),
            reuse_discovered_candidates=os.getenv("REUSE_DISCOVERED_CANDIDATES", "0") == "1",
            apify_token=os.getenv("APIFY_TOKEN", "").strip(),
            youtube_api_key=os.getenv("YOUTUBE_API_KEY", "").strip(),
            youtube_relevance_language=os.getenv("YOUTUBE_RELEVANCE_LANGUAGE", "ru").strip() or "ru",
            youtube_region_code=os.getenv("YOUTUBE_REGION_CODE", "").strip(),
            telegram_api_id=os.getenv("TELEGRAM_API_ID", "").strip(),
            telegram_api_hash=os.getenv("TELEGRAM_API_HASH", "").strip(),
            telegram_session_path=os.getenv("TELEGRAM_SESSION_PATH", "").strip(),
        )
