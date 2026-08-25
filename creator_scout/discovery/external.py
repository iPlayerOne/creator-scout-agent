"""YouTube and Telegram discovery stage."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.config import ScoutSettings
from ..core.domain import profile_from_external_record
from ..infrastructure.cache import Cache
from ..infrastructure.instagram import contextualize_search_query
from ..ports.progress import ProgressReporter, RunStage
from ..ranking.selection import CandidateSelector
from .factories import DiscoveryFactories


def discover_external_candidates(
    *,
    args: Any,
    settings: ScoutSettings,
    enabled_platforms: set[str],
    selector: CandidateSelector,
    cache: Cache,
    issues: list[dict[str, str]],
    progress: ProgressReporter,
    portrait: dict[str, Any],
    target_languages: str,
    target_geography: str,
    project_dir: Path,
    factories: DiscoveryFactories,
) -> None:
    terms = [str(term).strip() for term in portrait.get("search_terms", []) if str(term).strip()]
    product_topic = settings.product_search_topic
    terms = list(
        dict.fromkeys(
            [
                f"{product_topic} примерка",
                f"{product_topic} образы",
                f"{product_topic} обзор",
            ]
            + terms
        )
    )
    terms = [contextualize_search_query(term, target_languages, target_geography) for term in terms]
    platform_limit = settings.platform_candidate_limit

    if "youtube" in enabled_platforms and len(selector.evaluated) < args.candidate_limit:
        if not settings.youtube_api_key:
            issues.append(
                {
                    "row": "",
                    "value": "youtube",
                    "reason": "YouTube включён, но YOUTUBE_API_KEY не задан",
                }
            )
        else:
            progress.emit(
                RunStage.DISCOVERY,
                "ищу короткие видео и каналы через YouTube Data API",
                provider="YouTube Data API",
            )
            youtube = factories.youtube(
                settings.youtube_api_key,
                relevance_language=settings.youtube_relevance_language,
                region_code=settings.youtube_region_code,
            )
            records, discoveries, provider_issues = youtube.discover(
                terms[: args.queries_per_round],
                limit_per_query=args.search_limit,
                max_profiles=min(platform_limit, args.candidate_limit - len(selector.evaluated)),
            )
            _evaluate_records(records, discoveries, provider_issues, selector, cache, issues)

    if "telegram" not in enabled_platforms or len(selector.evaluated) >= args.candidate_limit:
        return
    api_id = settings.telegram_api_id
    api_hash = settings.telegram_api_hash
    session = settings.telegram_session_path
    if not api_id or not api_hash or not session:
        issues.append(
            {
                "row": "",
                "value": "telegram",
                "reason": "Telegram включён, но TELEGRAM_API_ID/API_HASH/SESSION_PATH заданы не полностью",
            }
        )
        return
    if not api_id.isdigit():
        issues.append(
            {
                "row": "",
                "value": "telegram",
                "reason": "TELEGRAM_API_ID должен быть целым числом",
            }
        )
        return

    progress.emit(
        RunStage.DISCOVERY,
        "ищу публичные каналы через Telegram Client API",
        provider="Telegram Client API",
    )
    session_path = Path(session).expanduser()
    if not session_path.is_absolute():
        session_path = project_dir / session_path
    telegram = factories.telegram(int(api_id), api_hash, str(session_path))
    records, discoveries, provider_issues = telegram.discover(
        terms[: args.queries_per_round],
        limit_per_query=args.search_limit,
        max_profiles=min(platform_limit, args.candidate_limit - len(selector.evaluated)),
    )
    _evaluate_records(records, discoveries, provider_issues, selector, cache, issues)


def _evaluate_records(
    records: list[dict[str, Any]],
    discoveries: list[dict[str, Any]],
    provider_issues: list[dict[str, str]],
    selector: CandidateSelector,
    cache: Cache,
    issues: list[dict[str, str]],
) -> None:
    issues.extend(provider_issues)
    profiles = [profile for record in records if (profile := profile_from_external_record(record)) is not None]
    for item in discoveries:
        identity = str(item.get("identity") or "")
        if identity:
            selector.provenance[identity] = item
    cache.add_candidate_profiles(profiles)
    selector.evaluate(profiles, stop_when_satisfied=False)
