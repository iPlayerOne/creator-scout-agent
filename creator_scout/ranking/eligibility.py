"""Deterministic campaign gates applied before expensive semantic matching."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from ..core.domain import Profile, post_text


@dataclass(frozen=True)
class EligibilityDecision:
    eligible: bool
    language: str
    geography: str
    reason: str = ""


_LANGUAGE_ALIASES = {
    "ru": {"ru", "rus", "russian", "русский", "рус"},
    "en": {"en", "eng", "english", "английский"},
}

_GEOGRAPHY_MARKERS = {
    "russia": {"russia", "россия", "москва", "moscow", "санкт-петербург", "spb", "казань"},
    "kazakhstan": {"kazakhstan", "казахстан", "алматы", "astana", "астана"},
    "belarus": {"belarus", "беларусь", "минск", "minsk"},
}


def _tokens(values: list[Any]) -> set[str]:
    return {
        token
        for value in values
        for token in re.findall(r"[a-zа-яё-]+", str(value).casefold())
        if token not in {"unknown", "неизвестно", "н", "д"}
    }


def _requested_languages(value: str) -> set[str]:
    raw = _tokens([value])
    requested: set[str] = set()
    for code, aliases in _LANGUAGE_ALIASES.items():
        if raw & aliases:
            requested.add(code)
    return requested


def _language_status(profile: Profile, card: dict[str, Any], target_languages: str) -> str:
    requested = _requested_languages(target_languages)
    if not requested:
        return "not_constrained"
    signals = _tokens(list(card.get("language_signals", [])))
    corpus = " ".join([profile.full_name, profile.bio] + [post_text(post) for post in profile.latest_posts[:5]])
    cyrillic = len(re.findall(r"[а-яё]", corpus.casefold()))
    latin = len(re.findall(r"[a-z]", corpus.casefold()))
    if "ru" in requested and (signals & _LANGUAGE_ALIASES["ru"] or cyrillic >= 8):
        return "confirmed"
    if "en" in requested and (signals & _LANGUAGE_ALIASES["en"] or latin >= 20):
        return "confirmed"
    # Reject only a clearly observed language mismatch. Sparse profiles stay
    # unknown and may be resolved by later evidence instead of being lost.
    if cyrillic + latin >= 30:
        return "mismatch"
    return "unknown"


def _geography_status(card: dict[str, Any], target_geography: str) -> str:
    requested_text = target_geography.casefold()
    requested = {
        region for region, markers in _GEOGRAPHY_MARKERS.items() if any(marker in requested_text for marker in markers)
    }
    if not requested:
        return "not_constrained"
    signals = _tokens(list(card.get("geography_signals", [])))
    if not signals:
        return "unknown"
    observed = {region for region, markers in _GEOGRAPHY_MARKERS.items() if signals & markers}
    if not observed:
        return "unknown"
    return "confirmed" if observed & requested else "mismatch"


def campaign_eligibility(
    profile: Profile,
    card: dict[str, Any],
    *,
    target_languages: str,
    target_geography: str,
) -> EligibilityDecision:
    """Reject clear campaign mismatches while preserving genuinely unknown data."""
    language = _language_status(profile, card, target_languages)
    geography = _geography_status(card, target_geography)
    reasons = []
    if language == "mismatch":
        reasons.append("язык публичного контента не соответствует кампании")
    if geography == "mismatch":
        reasons.append("явная география не соответствует кампании")
    return EligibilityDecision(
        eligible=not reasons,
        language=language,
        geography=geography,
        reason="; ".join(reasons),
    )
