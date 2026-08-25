"""Application pipeline orchestrating ingestion, analysis, discovery and reporting."""

from __future__ import annotations

import argparse
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable

from ..analysis import PortraitBuilder, ProfileAnalyzer, ReferenceCurator, analyze_reference_base
from ..core.config import ScoutSettings
from ..core.domain import display_profile_handle
from ..discovery import DiscoveryFactories, discover_candidates
from ..infrastructure.cache import Cache
from ..infrastructure.instagram import (
    load_seed_handles as _load_seed_handles,
)
from ..infrastructure.instagram import parse_candidate_handles
from ..infrastructure.llm import LLMGateway
from ..infrastructure.providers import ApifyProvider
from ..infrastructure.runtime import http_text, load_env_file, now_iso
from ..infrastructure.usage import UsageLedger
from ..outreach import OfferWriter
from ..ports.contracts import ProfileProviderPort
from ..ports.progress import RunStage, stderr_progress_reporter
from ..ranking.matching import CandidateMatcher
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
    # Explicit CLI overrides make model experiments reproducible without
    # editing .env or leaking experiment state into the dashboard process.
    settings = replace(
        settings,
        profile_model=(getattr(args, "profile_model", "") or settings.profile_model),
        judge_model=(getattr(args, "judge_model", "") or settings.judge_model),
        copy_model=(getattr(args, "copy_model", "") or settings.copy_model),
    )
    # Demo is a deterministic, offline smoke-test contract. A configured key
    # must not silently turn it into a paid or network-dependent run.
    if args.mode == "demo":
        settings = replace(settings, openai_api_key="", apify_token="")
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
    usage = UsageLedger()
    gateway = LLMGateway(settings, usage, cache)
    profile_analyzer = ProfileAnalyzer(
        target_languages,
        target_geography,
        settings,
        gateway=gateway,
    )
    reference_curator = ReferenceCurator(gateway, judge_model=settings.judge_model)
    portrait_builder = PortraitBuilder(
        gateway,
        judge_model=settings.judge_model,
        target_languages=target_languages,
        target_geography=target_geography,
    )
    matcher = CandidateMatcher(
        gateway,
        target_languages=target_languages,
        target_geography=target_geography,
        judge_model=settings.judge_model,
    )
    offer_writer = OfferWriter(gateway, settings)

    progress = stderr_progress_reporter(args.verbose)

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
        progress.emit(RunStage.INPUT, "читаю исходную таблицу")
        token = settings.apify_token
        if not token:
            raise RuntimeError(
                "Для --mode live добавьте APIFY_TOKEN в .env. Для проверки без ключа используйте --mode demo."
            )
        supplied_seed_handles = parse_candidate_handles(args.seed_handles)
        if supplied_seed_handles:
            valid_handles = supplied_seed_handles
            source_label = "manual Instagram profile list"
        elif args.use_cached_seeds and cache.seed_profiles():
            valid_handles = [profile.username for profile in cache.seed_profiles()]
            source_label = "cached reference profiles"
        else:
            if not args.sheet_url:
                raise RuntimeError("For live mode provide --sheet-url, --seed-handles, or DEFAULT_SHEET_URL")
            valid_handles, input_issues = load_seed_handles(args.sheet_url, args.sheet_name)
            issues.extend(input_issues)
            source_label = args.sheet_url
        provider = dependencies.profile_provider(token, args.actor_id)
        attach_usage = getattr(provider, "attach_usage", None)
        if callable(attach_usage):
            attach_usage(usage)
        if args.use_cached_seeds:
            seed_profiles = cache.seed_profiles()
            if not seed_profiles:
                raise RuntimeError("Кэш референсов пуст: сначала выполните пакетный сбор без --use-cached-seeds")
            cached_names = {profile.username for profile in seed_profiles}
            missing_seed_handles = [handle for handle in valid_handles if handle not in cached_names]
            if missing_seed_handles:
                progress.emit(
                    RunStage.ENRICHMENT,
                    f"дополучаю {len(missing_seed_handles)} отсутствующих референсов",
                    total=len(missing_seed_handles),
                    provider="Apify",
                )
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
            progress.emit(
                RunStage.ENRICHMENT,
                f"использую {len(seed_profiles)} референсов из кэша/дополнения",
                processed=len(seed_profiles),
                total=len(valid_handles),
                provider="cache",
            )
        else:
            source_handles = valid_handles[args.seed_offset :]
            limit = source_handles if args.seed_limit == 0 else source_handles[: args.seed_limit]
            progress.emit(
                RunStage.ENRICHMENT,
                f"получаю {len(limit)} референсов через Apify",
                total=len(limit),
                provider="Apify",
            )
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

    reference_analysis = analyze_reference_base(
        profiles=seed_profiles,
        profile_analyzer=profile_analyzer,
        reference_curator=reference_curator,
        portrait_builder=portrait_builder,
        cache=cache,
        vision=not args.no_vision,
        platforms=enabled_platforms,
        target_languages=target_languages,
        target_geography=target_geography,
        workers=settings.analysis_workers,
        progress=progress,
    )
    all_seed_profiles = reference_analysis.all_profiles
    seed_profiles = reference_analysis.curated_profiles
    seed_cards = reference_analysis.curated_cards
    seed_audit_records = reference_analysis.audit_records
    portrait = reference_analysis.portrait
    issues.extend(reference_analysis.exclusions)

    provenance: dict[str, dict[str, Any]] = {}
    input_usernames = set(valid_handles)

    selector = CandidateSelector(
        profile_analyzer=profile_analyzer,
        matcher=matcher,
        target_languages=target_languages,
        target_geography=target_geography,
        cache=cache,
        seed_profiles=seed_profiles,
        seed_cards=seed_cards,
        input_usernames=input_usernames,
        provenance=provenance,
        policy=SelectionPolicy(
            top=args.top,
            # Offline demo has no visual input by design, so deterministic
            # scoring caps it at 64. Live thresholds remain untouched.
            min_fit=min(args.min_fit, 64.0) if args.mode == "demo" else args.min_fit,
            min_confidence=args.min_confidence,
            min_results=args.min_results,
            no_vision=args.no_vision,
            allowed_product_roles=frozenset(allowed_product_roles),
            allow_fallback_finalists=args.mode == "demo",
            require_visual_evidence=args.mode == "live" and not args.no_vision,
            require_post_evidence=args.mode == "live",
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
            usage=usage,
        )
    finalists = selector.finalists()
    # Offers are generated only for the shortlisted profiles, not for every
    # candidate considered during discovery.
    profile_by_url = {profile.url: profile for profile in selector.candidate_profiles}

    def draft_offer(finalist: dict[str, Any]) -> str:
        profile = profile_by_url[finalist["profile_url"]]
        progress.emit(
            RunStage.OFFERS,
            f"пишу оффер для {profile.platform}: {display_profile_handle(profile)}",
            provider="OpenAI" if profile_analyzer.client else "fallback",
        )
        return offer_writer.draft(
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

    progress.emit(RunStage.EXPORT, "записываю итоговые файлы")

    RunArtifacts(
        args=args,
        output_dir=output_dir,
        run_id=run_id,
        started_at=started_at,
        started_monotonic=started_monotonic,
        source_label=source_label,
        enabled_platforms=enabled_platforms,
        models={
            "profile": settings.profile_model,
            "judge": settings.judge_model,
            "copy": settings.copy_model,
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
        usage=usage.snapshot(),
    ).write()
    print(f"Done. Results: {output_dir / 'results.csv'}")
    print(f"Report:  {output_dir / 'run_report.md'}")
    return 0
