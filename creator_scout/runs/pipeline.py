"""Application pipeline orchestrating ingestion, analysis, discovery and reporting."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..analysis.service import Analyzer
from ..core.config import ScoutSettings
from ..core.domain import (
    Profile,
    display_profile_handle,
    profile_content_fingerprint,
    profile_identity,
)
from ..discovery import DiscoveryFactories, discover_candidates
from ..infrastructure.cache import Cache
from ..infrastructure.instagram import (
    load_seed_handles as _load_seed_handles,
)
from ..infrastructure.instagram import parse_candidate_handles
from ..infrastructure.providers import ApifyProvider
from ..infrastructure.runtime import http_text, load_env_file, now_iso
from ..ports.contracts import ProfileProviderPort
from ..ranking.selection import CandidateSelector, SelectionPolicy
from .artifacts import RunArtifacts
from .fixtures import demo_profiles


@dataclass(frozen=True)
class PipelineDependencies:
    """Replace external adapters in tests or another deployment."""

    profile_provider: Callable[[str, str], ProfileProviderPort] = ApifyProvider
    discovery: DiscoveryFactories = field(default_factory=DiscoveryFactories)


def load_seed_handles(sheet_url: str, sheet_name: str) -> tuple[list[str], list[dict[str, str]]]:
    return _load_seed_handles(sheet_url, sheet_name, http_text)


def reference_analysis_fingerprint(
    profiles: list[Profile],
    *,
    analyzer_signature: str,
    vision: bool,
    platforms: set[str],
) -> str:
    payload = {
        "version": 1,
        "analyzer_signature": analyzer_signature,
        "vision": vision,
        "platforms": sorted(platforms),
        "profiles": [
            {
                "identity": profile_identity(profile),
                "content": profile_content_fingerprint(profile),
            }
            for profile in profiles
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def run(
    args: argparse.Namespace,
    dependencies: PipelineDependencies | None = None,
) -> int:
    dependencies = dependencies or PipelineDependencies()
    started_at = now_iso()
    started_monotonic = time.monotonic()
    project_dir = Path(__file__).resolve().parents[2]
    load_env_file(project_dir / ".env")
    settings = ScoutSettings.from_env()
    target_languages = args.target_languages or settings.target_languages or settings.target_language
    target_geography = args.target_geography or settings.target_geography
    enabled_platforms = {
        item.strip().lower()
        for item in (args.platforms or settings.enabled_platforms).split(",")
        if item.strip().lower() in {"instagram", "youtube", "telegram"}
    } or {"instagram"}
    allowed_product_roles = {role.strip() for role in settings.allowed_product_roles if role.strip()}
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    run_id = output_dir.name if re.fullmatch(r"[a-f0-9]{8,32}", output_dir.name) else uuid.uuid4().hex[:12]
    shared_cache_dir = Path(args.cache_dir).resolve() if args.cache_dir else None
    cache = Cache(output_dir, fresh=args.fresh, cache_dir=shared_cache_dir)
    issues: list[dict[str, str]] = []
    analyzer = Analyzer(target_languages, target_geography, settings)

    def progress(message: str) -> None:
        if args.verbose:
            print(f"[progress] {message}", file=sys.stderr, flush=True)

    if args.mode == "demo":
        all_profiles = demo_profiles()
        seed_profiles = all_profiles[:2]
        valid_handles = [profile.username for profile in seed_profiles]
        pending_demo_profiles = all_profiles[2:]
        source_label = "synthetic demo fixture"
        token = ""
        provider = None
        supplied_handles: list[str] = []
    else:
        progress("читаю исходную таблицу")
        token = settings.apify_token
        if not token:
            raise RuntimeError(
                "Для --mode live добавьте APIFY_TOKEN в .env. Для проверки без ключа используйте --mode demo."
            )
        supplied_seed_handles = parse_candidate_handles(args.seed_handles)
        if supplied_seed_handles:
            valid_handles = supplied_seed_handles
            source_label = "manual Instagram profile list"
        else:
            if not args.sheet_url:
                raise RuntimeError("For live mode provide --sheet-url, --seed-handles, or DEFAULT_SHEET_URL")
            valid_handles, input_issues = load_seed_handles(args.sheet_url, args.sheet_name)
            issues.extend(input_issues)
            source_label = args.sheet_url
        provider = dependencies.profile_provider(token, args.actor_id)
        if args.use_cached_seeds:
            seed_profiles = cache.seed_profiles()
            if not seed_profiles:
                raise RuntimeError("Кэш референсов пуст: сначала выполните пакетный сбор без --use-cached-seeds")
            cached_names = {profile.username for profile in seed_profiles}
            missing_seed_handles = [handle for handle in valid_handles if handle not in cached_names]
            if missing_seed_handles:
                progress(f"дополучаю {len(missing_seed_handles)} отсутствующих референсов")
                fetched_seeds, provider_issues = provider.profiles(missing_seed_handles)
                issues.extend(provider_issues)
                private_seeds = [profile for profile in fetched_seeds if profile.is_private]
                issues.extend(
                    {
                        "row": "",
                        "value": f"@{profile.username}",
                        "reason": "Закрытый профиль: содержимое нельзя проверить",
                    }
                    for profile in private_seeds
                )
                seed_profiles.extend(profile for profile in fetched_seeds if not profile.is_private)
                cache.add_seed_profiles(seed_profiles)
            progress(f"использую {len(seed_profiles)} референсов из кэша/дополнения")
        else:
            source_handles = valid_handles[args.seed_offset :]
            limit = source_handles if args.seed_limit == 0 else source_handles[: args.seed_limit]
            progress(f"получаю {len(limit)} референсов через Apify")
            seed_profiles, provider_issues = provider.profiles(limit)
            issues.extend(provider_issues)
            private_seeds = [profile for profile in seed_profiles if profile.is_private]
            issues.extend(
                {"row": "", "value": f"@{profile.username}", "reason": "Закрытый профиль: содержимое нельзя проверить"}
                for profile in private_seeds
            )
            seed_profiles = [profile for profile in seed_profiles if not profile.is_private]
            cache.add_seed_profiles(seed_profiles)
        supplied_handles = parse_candidate_handles(args.candidate_handles)

    if len(seed_profiles) < 2:
        provider_reasons = list(dict.fromkeys(item.get("reason", "") for item in issues if item.get("reason")))
        details = "; ".join(provider_reasons[:3])
        suffix = f" Причина: {details}" if details else ""
        raise RuntimeError(f"Провайдер вернул {len(seed_profiles)} публичных референсов; нужно минимум 2.{suffix}")

    all_seed_profiles = list(seed_profiles)
    reference_fingerprint = reference_analysis_fingerprint(
        seed_profiles,
        analyzer_signature=analyzer.reference_analysis_signature(),
        vision=not args.no_vision,
        platforms=enabled_platforms,
    )
    cached_reference_analysis = cache.load_reference_analysis(reference_fingerprint)
    cache_is_usable = bool(
        cached_reference_analysis
        and isinstance(cached_reference_analysis.get("all_seed_cards"), list)
        and len(cached_reference_analysis["all_seed_cards"]) == len(seed_profiles)
        and isinstance(cached_reference_analysis.get("include_flags"), list)
        and len(cached_reference_analysis["include_flags"]) == len(seed_profiles)
        and isinstance(cached_reference_analysis.get("exclusion_reasons"), list)
        and len(cached_reference_analysis["exclusion_reasons"]) == len(seed_profiles)
        and isinstance(cached_reference_analysis.get("portrait"), dict)
        and isinstance(cached_reference_analysis.get("cluster_summary"), str)
        and (analyzer.client is None or cached_reference_analysis.get("quality") == "llm")
    )
    if cache_is_usable:
        progress(f"анализирую {len(seed_profiles)} референсов: использую сохранённый результат")
        all_seed_cards = cached_reference_analysis["all_seed_cards"]
        include_flags = cached_reference_analysis["include_flags"]
        exclusion_reasons = cached_reference_analysis["exclusion_reasons"]
        cluster_summary = cached_reference_analysis["cluster_summary"]
        cached_portrait = cached_reference_analysis["portrait"]
    else:
        progress(f"анализирую {len(seed_profiles)} референсов моделью {analyzer.model}")
        analysis_workers = settings.analysis_workers
        with ThreadPoolExecutor(max_workers=analysis_workers, thread_name_prefix="profile-analysis") as executor:
            all_seed_cards = list(
                executor.map(
                    lambda profile: analyzer.profile_card(profile, cache, vision=not args.no_vision),
                    seed_profiles,
                )
            )
        progress("динамически отделяю креаторов от брендов и выбросов")
        include_flags, exclusion_reasons, cluster_summary = analyzer.curate_references(
            seed_profiles,
            all_seed_cards,
        )
        cached_portrait = None
    curated_profiles: list[Profile] = []
    curated_cards: list[dict[str, Any]] = []
    seed_audit_records: list[dict[str, Any]] = []
    for profile, card, include, reason in zip(seed_profiles, all_seed_cards, include_flags, exclusion_reasons):
        seed_audit_records.append(
            {
                "profile": asdict(profile),
                "card": card,
                "included_in_portrait": include,
                "decision_reason": reason,
            }
        )
        if include:
            curated_profiles.append(profile)
            curated_cards.append(card)
        else:
            issues.append(
                {
                    "row": "",
                    "value": f"@{profile.username}",
                    "reason": f"Динамический фильтр референсов: {reason or card.get('exclusion_reason') or 'выброс'}",
                }
            )
    seed_profiles, seed_cards = curated_profiles, curated_cards
    if len(seed_profiles) < 2:
        raise RuntimeError("После динамической очистки осталось меньше двух референсных креаторов")
    if cached_portrait:
        progress("собираю портрет базы: использую сохранённый результат")
        portrait = dict(cached_portrait)
    else:
        progress("собираю портрет базы")
        portrait = analyzer.portrait(seed_cards)
        portrait["target_languages"] = target_languages
        portrait["target_geography"] = target_geography
        portrait["enabled_platforms"] = sorted(enabled_platforms)
        portrait["dominant_cluster_summary"] = cluster_summary
        reference_quality = (
            "llm"
            if portrait.get("analysis_mode") == "llm"
            and not cluster_summary.startswith("Fallback:")
            and all(str(card.get("analysis_mode", "")).startswith("llm_") for card in all_seed_cards)
            else "heuristic"
        )
        if analyzer.client is None or reference_quality == "llm":
            cache.save_reference_analysis(
                reference_fingerprint,
                {
                    "all_seed_cards": all_seed_cards,
                    "include_flags": include_flags,
                    "exclusion_reasons": exclusion_reasons,
                    "cluster_summary": cluster_summary,
                    "portrait": portrait,
                    "quality": reference_quality,
                },
            )

    provenance: dict[str, dict[str, Any]] = {}
    input_usernames = set(valid_handles)

    selector = CandidateSelector(
        analyzer=analyzer,
        cache=cache,
        seed_profiles=seed_profiles,
        seed_cards=seed_cards,
        input_usernames=input_usernames,
        provenance=provenance,
        policy=SelectionPolicy(
            top=args.top,
            min_fit=args.min_fit,
            min_confidence=args.min_confidence,
            min_results=args.min_results,
            no_vision=args.no_vision,
            allowed_product_roles=frozenset(allowed_product_roles),
        ),
        workers=settings.analysis_workers,
        progress=progress,
    )

    if args.mode == "demo":
        for rank, profile in enumerate(pending_demo_profiles, start=1):
            provenance[profile.username] = {
                "handle": profile.username,
                "search_query": "synthetic demo",
                "search_round": 1,
                "search_rank": rank,
                "source": "demo",
            }
        selector.evaluate(
            pending_demo_profiles,
            stop_when_satisfied=not bool(getattr(args, "benchmark_pool_size", 0)),
        )
    elif not args.skip_discovery:
        discover_candidates(
            args=args,
            settings=settings,
            enabled_platforms=enabled_platforms,
            selector=selector,
            cache=cache,
            issues=issues,
            progress=progress,
            supplied_handles=supplied_handles,
            provider=provider,
            portrait=portrait,
            target_languages=target_languages,
            target_geography=target_geography,
            allowed_product_roles=allowed_product_roles,
            token=token,
            seed_profiles=seed_profiles,
            project_dir=project_dir,
            factories=dependencies.discovery,
        )
    finalists = selector.finalists()
    # Offers are generated only for the shortlisted profiles, not for every
    # candidate considered during discovery.
    profile_by_url = {profile.url: profile for profile in selector.candidate_profiles}

    def draft_offer(finalist: dict[str, Any]) -> str:
        profile = profile_by_url[finalist["profile_url"]]
        progress(f"пишу оффер для {profile.platform}: {display_profile_handle(profile)}")
        return analyzer.offer(
            profile,
            finalist["why_fits"],
            finalist["evidence"],
            finalist["personalization_hook"],
            finalist["personalization_post_urls"],
        )

    if finalists:
        with ThreadPoolExecutor(
            max_workers=min(settings.analysis_workers, len(finalists)),
            thread_name_prefix="offer-generation",
        ) as executor:
            offers = list(executor.map(draft_offer, finalists))
        for finalist, offer in zip(finalists, offers):
            finalist["offer_draft"] = offer

    progress("записываю итоговые файлы")

    RunArtifacts(
        args=args,
        output_dir=output_dir,
        run_id=run_id,
        started_at=started_at,
        started_monotonic=started_monotonic,
        source_label=source_label,
        enabled_platforms=enabled_platforms,
        models={
            "profile": analyzer.model,
            "judge": analyzer.judge_model,
            "copy": analyzer.copy_model,
        },
        valid_handles=valid_handles,
        issues=issues,
        all_seed_profiles=all_seed_profiles,
        seed_profiles=seed_profiles,
        seed_audit_records=seed_audit_records,
        selector=selector,
        finalists=finalists,
        portrait=portrait,
        provenance=provenance,
    ).write()
    print(f"Done. Results: {output_dir / 'results.csv'}")
    print(f"Report:  {output_dir / 'run_report.md'}")
    return 0
