"""Deterministic discovery budget and cache-priority policies."""

from __future__ import annotations

import re
from typing import Any

from ..core.domain import Profile, post_text, profile_cache_key
from ..infrastructure.cache import Cache
from ..ranking.selection import CandidateSelector


def product_search_queries(product_topic: str, target_languages: str) -> list[str]:
    """Generate deterministic product-first queries before broader portrait expansion."""
    language = target_languages.casefold()
    russian_campaign = any(marker in language for marker in ("ru", "rus", "рус"))
    if product_topic.casefold() == "женская одежда" and russian_campaign:
        return [
            "примеркаодежды",
            "женскиеобразы",
            "капсульныйгардероб",
            "стилизацияодежды",
            "обзородежды",
            "модныенаходки",
        ]
    if product_topic.casefold() == "женская одежда":
        return [
            "womenswear try on",
            "outfit ideas creator",
            "capsule wardrobe",
            "clothing styling",
            "fashion review creator",
            "fashion finds",
        ]
    return [
        f"{product_topic} обзор блогер",
        f"{product_topic} подборка блогер",
        f"{product_topic} creator",
        f"{product_topic} личный опыт блогер",
        f"{product_topic} стилизация блогер",
        f"{product_topic} review creator",
    ]


def benchmark_pool_target(args: Any) -> int:
    requested = max(0, int(getattr(args, "benchmark_pool_size", 0) or 0))
    return min(int(args.candidate_limit), requested)


def needs_more_candidates(selector: CandidateSelector, args: Any) -> bool:
    """Keep normal runs cheap, but collect a wider pool for explicit evaluation."""
    shortlist_incomplete = len(selector.finalists()) < int(args.min_results)
    benchmark_target = benchmark_pool_target(args)
    benchmark_incomplete = benchmark_target > 0 and len(selector.candidate_card_records) < benchmark_target
    return shortlist_incomplete or benchmark_incomplete


def cached_candidate_priority(
    profile: Profile,
    cache: Cache,
    allowed_product_roles: set[str],
) -> tuple[int, int, int, str]:
    """Rank cached profiles using only previously observed campaign signals."""
    card = cache.load_card(profile_cache_key(profile)) or {}
    role = str(card.get("product_role", "unknown"))
    languages = " ".join(map(str, card.get("language_signals", []))).casefold()
    geography = " ".join(map(str, card.get("geography_signals", []))).casefold()
    corpus = " ".join([profile.bio, profile.full_name] + [post_text(post) for post in profile.latest_posts[:3]])
    language_match = int("russian" in languages or "рус" in languages or bool(re.search(r"[А-Яа-яЁё]", corpus)))
    geography_match = int(
        any(
            marker in geography
            for marker in (
                "russia",
                "росси",
                "moscow",
                "моск",
                "kazakh",
                "казах",
                "belarus",
                "беларус",
            )
        )
    )
    role_match = int(role in allowed_product_roles)
    return role_match, language_match, geography_match, profile.username
