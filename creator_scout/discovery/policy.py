"""Deterministic discovery budget and cache-priority policies."""

from __future__ import annotations

import re
from typing import Any

from ..core.domain import Profile, post_text, profile_cache_key
from ..infrastructure.cache import Cache
from ..ranking.selection import CandidateSelector


def benchmark_pool_target(args: Any) -> int:
    requested = max(0, int(getattr(args, "benchmark_pool_size", 0) or 0))
    return min(int(args.candidate_limit), requested)


def needs_more_candidates(selector: CandidateSelector, args: Any) -> bool:
    """Keep normal runs cheap, but collect a wider pool for explicit evaluation."""
    shortlist_incomplete = len(selector.finalists()) < int(args.min_results)
    benchmark_target = benchmark_pool_target(args)
    benchmark_incomplete = (
        benchmark_target > 0
        and len(selector.candidate_card_records) < benchmark_target
    )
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
    corpus = " ".join(
        [profile.bio, profile.full_name]
        + [post_text(post) for post in profile.latest_posts[:3]]
    )
    language_match = int(
        "russian" in languages
        or "рус" in languages
        or bool(re.search(r"[А-Яа-яЁё]", corpus))
    )
    geography_match = int(any(
        marker in geography
        for marker in (
            "russia", "росси", "moscow", "моск", "kazakh", "казах",
            "belarus", "беларус",
        )
    ))
    role_match = int(role in allowed_product_roles)
    return role_match, language_match, geography_match, profile.username
