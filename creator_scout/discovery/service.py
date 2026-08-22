"""Discovery use case coordinating cache and platform provider adapters."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..core.config import ScoutSettings
from ..core.domain import Profile, profile_identity
from ..infrastructure.cache import Cache
from ..infrastructure.instagram import contextualize_search_query, valid_instagram_handle
from ..ports.contracts import ProfileProviderPort
from ..ranking.selection import CandidateSelector
from .external import discover_external_candidates
from .factories import DiscoveryFactories
from .policy import benchmark_pool_target, cached_candidate_priority, needs_more_candidates


def discover_candidates(
    *,
    args: Any,
    settings: ScoutSettings,
    enabled_platforms: set[str],
    selector: CandidateSelector,
    cache: Cache,
    issues: list[dict[str, str]],
    progress: Callable[[str], None],
    supplied_handles: list[str],
    provider: ProfileProviderPort | None,
    portrait: dict[str, Any],
    target_languages: str,
    target_geography: str,
    allowed_product_roles: set[str],
    token: str,
    seed_profiles: list[Profile],
    project_dir: Path,
    factories: DiscoveryFactories | None = None,
) -> None:
    """Populate and score candidates while keeping provider logic out of the pipeline."""
    if provider is None:
        raise RuntimeError("Instagram profile provider is unavailable in live mode")
    provenance = selector.provenance
    input_usernames = selector.input_usernames
    factories = factories or DiscoveryFactories()
    stop_after_shortlist = benchmark_pool_target(args) == 0

    if args.reuse_cached_candidates:
        cached_profiles = [
            profile for profile in cache.all_candidate_profiles()
            if profile.platform in enabled_platforms
        ]
        cached_profiles.sort(
            key=lambda profile: cached_candidate_priority(
                profile, cache, allowed_product_roles,
            ),
            reverse=True,
        )
        cached_profiles = cached_profiles[:args.candidate_limit]
        if not cached_profiles:
            raise RuntimeError("Кэш кандидатов пуст: сначала нужен хотя бы один живой запуск")
        for rank, profile in enumerate(cached_profiles, start=1):
            identity = profile_identity(profile)
            provenance[identity] = {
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
        progress(f"переоцениваю {len(cached_profiles)} кандидатов из локального кэша без Apify")
        selector.evaluate(cached_profiles, stop_when_satisfied=stop_after_shortlist)
    elif supplied_handles:
        selected = supplied_handles[:args.candidate_limit]
        for rank, handle in enumerate(selected, start=1):
            provenance[handle] = {
                "handle": handle, "search_query": "manual_override",
                "search_round": 0, "search_rank": rank, "source": "manual_override",
            }
        cached_profiles = cache.candidate_profiles(selected)
        cached_names = {profile.username for profile in cached_profiles}
        fetched, fetch_issues = provider.profiles([handle for handle in selected if handle not in cached_names])
        issues.extend(fetch_issues)
        cache.add_candidate_profiles(fetched)
        selector.evaluate(cached_profiles + fetched, stop_when_satisfied=stop_after_shortlist)
    else:
        discover_external_candidates(
            args=args,
            settings=settings,
            enabled_platforms=enabled_platforms,
            selector=selector,
            cache=cache,
            issues=issues,
            progress=progress,
            portrait=portrait,
            target_languages=target_languages,
            target_geography=target_geography,
            project_dir=project_dir,
            factories=factories,
        )

        search_provider = factories.instagram_search(token) if "instagram" in enabled_platforms else None
        instagram_search_rounds = args.search_rounds if "instagram" in enabled_platforms else 0
        round_budget = max(1, (args.candidate_limit + args.search_rounds) // (args.search_rounds + 1))

        # Reuse profiles discovered by earlier live rounds before spending
        # provider credits again. Priority is based only on cached,
        # observable campaign signals; every profile is still rescored.
        reuse_discovered_candidates = settings.reuse_discovered_candidates
        cached_discoveries = (
            [
                profile for profile in cache.all_candidate_profiles()
                if profile.platform == "instagram" and profile.username not in input_usernames
            ]
            if reuse_discovered_candidates and "instagram" in enabled_platforms
            else []
        )

        cached_discoveries.sort(
            key=lambda profile: cached_candidate_priority(
                profile, cache, allowed_product_roles,
            ),
            reverse=True,
        )
        cached_selected = [
            profile for profile in cached_discoveries
            if cached_candidate_priority(
                profile, cache, allowed_product_roles,
            )[:2] == (1, 1)
        ][:args.candidate_limit]
        for rank, profile in enumerate(cached_selected, start=1):
            provenance[profile_identity(profile)] = {
                "handle": profile.username,
                "platform": profile.platform,
                "identity": profile_identity(profile),
                "search_query": "saved_discovery_cache",
                "query_origin": "local_cache",
                "query_rationale": "Ранее найден автоматически; повторно оценён без расхода Apify",
                "search_round": 0,
                "search_rank": rank,
                "source": "local_cache",
            }
        if cached_selected:
            progress(f"проверяю {len(cached_selected)} ранее найденных профилей без Apify")
            selector.evaluate(cached_selected, stop_when_satisfied=False)

        # Strong first source: Instagram's public relatedProfiles graph.
        related_to: dict[str, list[str]] = {}
        for reference in seed_profiles:
            for handle in reference.related_handles:
                if handle not in input_usernames and valid_instagram_handle(handle):
                    related_to.setdefault(handle, []).append(reference.username)
        related_ranked = sorted(related_to, key=lambda handle: (-len(related_to[handle]), handle))
        related_selected = (
            related_ranked[:round_budget]
            if "instagram" in enabled_platforms and needs_more_candidates(selector, args)
            else []
        )
        for rank, handle in enumerate(related_selected, start=1):
            provenance[handle] = {
                "handle": handle,
                "search_query": "related_to:" + ",".join(f"@{name}" for name in related_to[handle][:3]),
                "query_origin": "related_profiles",
                "query_rationale": "Instagram показывает профиль как связанный с несколькими подходящими референсами",
                "search_round": 0,
                "search_rank": rank,
                "source": "apify/profile-relatedProfiles",
            }
        if related_selected:
            progress(f"проверяю {len(related_selected)} профилей из relatedProfiles")
            cached_profiles = cache.candidate_profiles(related_selected)
            cached_names = {profile.username for profile in cached_profiles}
            fetched, fetch_issues = provider.profiles([handle for handle in related_selected if handle not in cached_names])
            issues.extend(fetch_issues)
            cache.add_candidate_profiles(fetched)
            selector.evaluate(
                cached_profiles + fetched,
                stop_when_satisfied=stop_after_shortlist,
            )

        raw_terms = [str(term).strip() for term in portrait.get("search_terms", []) if str(term).strip()]
        fallback_terms = [
            str(term).strip() for term in portrait.get("core_signals", []) + portrait.get("optional_signals", [])
            if str(term).strip()
        ]
        query_pool = list(dict.fromkeys(raw_terms + fallback_terms))
        product_topic = settings.product_search_topic
        product_queries = (
            [
                "примеркаодежды",
                "женскиеобразы",
                "outfitideas",
                "капсульныйгардероб",
                "стилизацияодежды",
                "fashionhaul",
            ]
            if product_topic.casefold() == "женская одежда"
            else [
                f"{product_topic} обзор блогер",
                f"{product_topic} подборка блогер",
                f"{product_topic} reels creator",
                f"{product_topic} личный опыт блогер",
                f"{product_topic} стилизация блогер",
                f"{product_topic} review creator",
            ]
        )
        # Product-specific discovery comes first. Broad portrait terms are
        # retained for later expansion rounds.
        query_pool = list(dict.fromkeys(product_queries + query_pool))
        if not query_pool:
            raise RuntimeError("Портрет не сформировал поисковые запросы")
        for round_number in range(1, instagram_search_rounds + 1):
            if not needs_more_candidates(selector, args) or len(selector.evaluated) >= args.candidate_limit:
                break
            start = (round_number - 1) * args.queries_per_round
            base_terms = query_pool[start:start + args.queries_per_round]
            if not base_terms:
                # Last-resort broadening keeps the run autonomous.
                base_terms = [f"{term} blogger" for term in query_pool[:3]]
            search_type = "popular" if all(term in product_queries for term in base_terms) else "user"
            contextual_terms = (
                base_terms
                if search_type == "popular"
                else [
                    contextualize_search_query(term, target_languages, target_geography)
                    for term in base_terms
                ]
            )
            query_metadata = {
                actual_term: {
                    "query_origin": "product_constraint" if term in product_queries else "portrait",
                    "query_rationale": (
                        f"Проверяет прямую совместимость с продуктом: {product_topic}"
                        if term in product_queries
                        else "Сформирован из повторяющихся признаков очищенной референсной базы"
                    ),
                }
                for term, actual_term in zip(base_terms, contextual_terms)
            }
            progress(f"поиск, раунд {round_number}: {', '.join(contextual_terms)}")
            if search_provider is None:
                break
            discoveries, search_issues = search_provider.users(
                contextual_terms[:args.queries_per_round],
                args.search_limit * round_number,
                round_number,
                search_type=search_type,
            )
            issues.extend(search_issues)
            new_handles: list[str] = []
            # Interleave results from all three queries by search rank
            # instead of letting the first query consume the whole budget.
            for item in sorted(discoveries, key=lambda row: int(row.get("search_rank", 999999))):
                handle = str(item["handle"])
                if handle in input_usernames or handle in selector.evaluated or handle in provenance:
                    continue
                item.update(query_metadata.get(str(item.get("search_query")), {}))
                provenance[handle] = item
                new_handles.append(handle)
                if len(new_handles) >= round_budget or len(selector.evaluated) + len(new_handles) >= args.candidate_limit:
                    break
            if not new_handles:
                continue
            cached_profiles = cache.candidate_profiles(new_handles)
            cached_names = {profile.username for profile in cached_profiles}
            missing = [handle for handle in new_handles if handle not in cached_names]
            fetched, fetch_issues = provider.profiles(missing)
            issues.extend(fetch_issues)
            cache.add_candidate_profiles(fetched)
            received = {profile.username for profile in cached_profiles + fetched}
            for handle in new_handles:
                if handle not in received:
                    provenance[handle].update({"status": "rejected", "rejection_reason": "profile_not_returned"})
            selector.evaluate(
                cached_profiles + fetched,
                stop_when_satisfied=stop_after_shortlist,
            )
