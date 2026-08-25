"""Reference-base analysis use case, independent from run delivery and discovery."""

from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

from ..core.domain import Profile, profile_content_fingerprint, profile_identity
from ..infrastructure.cache import Cache
from ..ports.progress import ProgressReporter, RunStage
from .reference_services import PortraitBuilder, ReferenceCurator
from .service import ProfileAnalyzer


@dataclass(frozen=True)
class ReferenceAnalysisResult:
    all_profiles: list[Profile]
    all_cards: list[dict[str, Any]]
    curated_profiles: list[Profile]
    curated_cards: list[dict[str, Any]]
    audit_records: list[dict[str, Any]]
    portrait: dict[str, Any]
    exclusions: list[dict[str, str]]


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


def analyze_reference_base(
    *,
    profiles: list[Profile],
    profile_analyzer: ProfileAnalyzer,
    reference_curator: ReferenceCurator,
    portrait_builder: PortraitBuilder,
    cache: Cache,
    vision: bool,
    platforms: set[str],
    target_languages: str,
    target_geography: str,
    workers: int,
    progress: ProgressReporter,
) -> ReferenceAnalysisResult:
    """Build one curated portrait and return a complete, auditable decision set."""
    fingerprint = reference_analysis_fingerprint(
        profiles,
        analyzer_signature=hashlib.sha256(
            "|".join((
                profile_analyzer.profile_card_signature(),
                reference_curator.signature(),
                portrait_builder.signature(),
            )).encode("utf-8")
        ).hexdigest(),
        vision=vision,
        platforms=platforms,
    )
    cached = cache.load_reference_analysis(fingerprint)
    cache_is_usable = bool(
        cached
        and isinstance(cached.get("all_seed_cards"), list)
        and len(cached["all_seed_cards"]) == len(profiles)
        and isinstance(cached.get("include_flags"), list)
        and len(cached["include_flags"]) == len(profiles)
        and isinstance(cached.get("exclusion_reasons"), list)
        and len(cached["exclusion_reasons"]) == len(profiles)
        and isinstance(cached.get("portrait"), dict)
        and isinstance(cached.get("cluster_summary"), str)
        and (profile_analyzer.client is None or cached.get("quality") == "llm")
    )
    if cache_is_usable:
        progress.emit(
            RunStage.ENRICHMENT,
            f"анализирую {len(profiles)} референсов: использую сохранённый результат",
            processed=len(profiles),
            total=len(profiles),
            provider="cache",
        )
        all_cards = cached["all_seed_cards"]
        include_flags = cached["include_flags"]
        exclusion_reasons = cached["exclusion_reasons"]
        cluster_summary = cached["cluster_summary"]
        cached_portrait = cached["portrait"]
    else:
        progress.emit(
            RunStage.ENRICHMENT,
            f"анализирую {len(profiles)} референсов моделью {profile_analyzer.model}",
            total=len(profiles),
            provider="OpenAI" if profile_analyzer.client else "fallback",
        )
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="profile-analysis") as executor:
            all_cards = list(
                executor.map(
                    lambda profile: profile_analyzer.profile_card(profile, cache, vision=vision),
                    profiles,
                )
            )
        progress.emit(RunStage.CURATION, "динамически отделяю креаторов от брендов и выбросов")
        include_flags, exclusion_reasons, cluster_summary = reference_curator.curate(
            profiles,
            all_cards,
        )
        cached_portrait = None

    curated_profiles: list[Profile] = []
    curated_cards: list[dict[str, Any]] = []
    audit_records: list[dict[str, Any]] = []
    exclusions: list[dict[str, str]] = []
    for profile, card, include, reason in zip(
        profiles,
        all_cards,
        include_flags,
        exclusion_reasons,
    ):
        audit_records.append(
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
            exclusions.append(
                {
                    "row": "",
                    "value": f"@{profile.username}",
                    "reason": (
                        "Динамический фильтр референсов: "
                        f"{reason or card.get('exclusion_reason') or 'выброс'}"
                    ),
                }
            )
    if len(curated_profiles) < 2:
        raise RuntimeError("После динамической очистки осталось меньше двух референсных креаторов")

    if cached_portrait:
        progress.emit(
            RunStage.PORTRAIT,
            "собираю портрет базы: использую сохранённый результат",
            provider="cache",
        )
        portrait = dict(cached_portrait)
    else:
        progress.emit(
            RunStage.PORTRAIT,
            "собираю портрет базы",
            provider="OpenAI" if profile_analyzer.client else "fallback",
        )
        portrait = portrait_builder.build(curated_cards)
        portrait["target_languages"] = target_languages
        portrait["target_geography"] = target_geography
        portrait["enabled_platforms"] = sorted(platforms)
        portrait["dominant_cluster_summary"] = cluster_summary
        reference_quality = (
            "llm"
            if portrait.get("analysis_mode") == "llm"
            and not cluster_summary.startswith("Fallback:")
            and all(str(card.get("analysis_mode", "")).startswith("llm_") for card in all_cards)
            else "heuristic"
        )
        if profile_analyzer.client is None or reference_quality == "llm":
            cache.save_reference_analysis(
                fingerprint,
                {
                    "all_seed_cards": all_cards,
                    "include_flags": include_flags,
                    "exclusion_reasons": exclusion_reasons,
                    "cluster_summary": cluster_summary,
                    "portrait": portrait,
                    "quality": reference_quality,
                },
            )

    return ReferenceAnalysisResult(
        all_profiles=list(profiles),
        all_cards=all_cards,
        curated_profiles=curated_profiles,
        curated_cards=curated_cards,
        audit_records=audit_records,
        portrait=portrait,
        exclusions=exclusions,
    )
