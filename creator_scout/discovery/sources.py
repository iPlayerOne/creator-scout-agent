"""Explicit candidate sources that do not perform autonomous search."""

from __future__ import annotations

from typing import Any

from ..core.domain import profile_identity
from ..infrastructure.cache import Cache
from ..ports.contracts import ProfileProviderPort
from ..ports.progress import ProgressReporter, RunStage
from ..ranking.selection import CandidateSelector
from .policy import cached_candidate_priority


def evaluate_cached_source(
    *,
    args: Any,
    enabled_platforms: set[str],
    selector: CandidateSelector,
    cache: Cache,
    progress: ProgressReporter,
    allowed_product_roles: set[str],
    stop_after_shortlist: bool,
) -> None:
    profiles = [profile for profile in cache.all_candidate_profiles() if profile.platform in enabled_platforms]
    profiles.sort(
        key=lambda profile: cached_candidate_priority(profile, cache, allowed_product_roles),
        reverse=True,
    )
    profiles = profiles[: args.candidate_limit]
    if not profiles:
        raise RuntimeError("Кэш кандидатов пуст: сначала нужен хотя бы один живой запуск")
    for rank, profile in enumerate(profiles, start=1):
        identity = profile_identity(profile)
        selector.provenance[identity] = {
            "identity": identity,
            "platform": profile.platform,
            "handle": profile.username,
            "search_query": "saved_discovery_cache",
            "query_origin": "local_cache",
            "query_rationale": "Повторная оценка ранее собранного профиля без расхода Apify",
            "search_round": 0,
            "search_rank": rank,
            "source": "local_cache",
        }
    progress.emit(
        RunStage.DISCOVERY,
        f"переоцениваю {len(profiles)} кандидатов из локального кэша без Apify",
        total=len(profiles),
        provider="cache",
    )
    selector.evaluate(profiles, stop_when_satisfied=stop_after_shortlist)


def evaluate_manual_source(
    *,
    args: Any,
    handles: list[str],
    selector: CandidateSelector,
    cache: Cache,
    provider: ProfileProviderPort,
    issues: list[dict[str, str]],
    stop_after_shortlist: bool,
) -> None:
    selected = handles[: args.candidate_limit]
    for rank, handle in enumerate(selected, start=1):
        selector.provenance[handle] = {
            "handle": handle,
            "search_query": "manual_override",
            "search_round": 0,
            "search_rank": rank,
            "source": "manual_override",
        }
    cached = [profile for profile in cache.candidate_profiles(selected) if args.no_vision or cache.has_visual(profile)]
    cached_names = {profile.username for profile in cached}
    fetched, fetch_issues = provider.profiles([handle for handle in selected if handle not in cached_names])
    issues.extend(fetch_issues)
    cache.add_candidate_profiles(fetched)
    selector.evaluate(cached + fetched, stop_when_satisfied=stop_after_shortlist)
