"""Discovery coordinator selecting explicit candidate-source strategies."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.config import ScoutSettings
from ..core.domain import Profile
from ..infrastructure.cache import Cache
from ..infrastructure.usage import UsageLedger
from ..ports.contracts import ProfileProviderPort
from ..ports.progress import ProgressReporter
from ..ranking.selection import CandidateSelector
from .external import discover_external_candidates
from .factories import DiscoveryFactories
from .instagram import InstagramDiscovery
from .policy import benchmark_pool_target
from .sources import evaluate_cached_source, evaluate_manual_source


def discover_candidates(
    *,
    args: Any,
    settings: ScoutSettings,
    enabled_platforms: set[str],
    selector: CandidateSelector,
    cache: Cache,
    issues: list[dict[str, str]],
    progress: ProgressReporter,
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
    usage: UsageLedger | None = None,
) -> None:
    """Choose one input mode, then coordinate enabled platform strategies."""
    factories = factories or DiscoveryFactories()
    stop_after_shortlist = benchmark_pool_target(args) == 0

    if args.reuse_cached_candidates:
        evaluate_cached_source(
            args=args,
            enabled_platforms=enabled_platforms,
            selector=selector,
            cache=cache,
            progress=progress,
            allowed_product_roles=allowed_product_roles,
            stop_after_shortlist=stop_after_shortlist,
        )
        return
    if supplied_handles:
        if provider is None:
            raise RuntimeError("Instagram profile provider is unavailable in live mode")
        evaluate_manual_source(
            args=args,
            handles=supplied_handles,
            selector=selector,
            cache=cache,
            provider=provider,
            issues=issues,
            stop_after_shortlist=stop_after_shortlist,
        )
        return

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
    if "instagram" in enabled_platforms:
        if provider is None:
            raise RuntimeError("Instagram profile provider is unavailable in live mode")
        InstagramDiscovery(
            args=args,
            settings=settings,
            selector=selector,
            cache=cache,
            issues=issues,
            progress=progress,
            provider=provider,
            portrait=portrait,
            target_languages=target_languages,
            target_geography=target_geography,
            allowed_product_roles=allowed_product_roles,
            token=token,
            seed_profiles=seed_profiles,
            factories=factories,
            stop_after_shortlist=stop_after_shortlist,
            usage=usage,
        ).run()
