"""Deterministic candidate matching used when semantic inference is unavailable."""

from __future__ import annotations

import statistics
from typing import Any

from ..core.domain import Profile, metric_engagement
from .contracts import CandidateMatch
from .evidence import build_evidence_items
from .scoring import deterministic_candidate_score

FIELD_GROUPS = {
    "visual": ["visual_style", "palette", "shot_style", "editing_style"],
    "content": ["topics", "content_formats"],
    "tone": ["tone"],
    "audience": ["audience_signals", "language_signals", "geography_signals"],
}
GROUP_WEIGHTS = {"visual": 0.40, "content": 0.30, "tone": 0.15, "audience": 0.15}


def _known_values(card: dict[str, Any], field_name: str) -> dict[str, str]:
    return {
        str(item).strip().casefold(): str(item).strip()
        for item in card.get(field_name, [])
        if str(item).strip() and "unknown" not in str(item).casefold()
    }


def _category_similarity(
    left: dict[str, Any],
    right: dict[str, Any],
    fields: list[str],
) -> float:
    scores = []
    for field_name in fields:
        left_values = set(_known_values(left, field_name))
        right_values = set(_known_values(right, field_name))
        if left_values and right_values:
            scores.append(len(left_values & right_values) / len(left_values | right_values))
    return statistics.mean(scores) if scores else 0.0


def _available_groups(
    candidate_card: dict[str, Any],
    reference_card: dict[str, Any],
) -> set[str]:
    return {
        group
        for group, fields in FIELD_GROUPS.items()
        if any(
            _known_values(candidate_card, field_name) and _known_values(reference_card, field_name)
            for field_name in fields
        )
    }


def _shared_signals(
    candidate_card: dict[str, Any],
    reference_card: dict[str, Any] | None,
) -> list[str]:
    if reference_card is None:
        return []
    shared: list[str] = []
    for field_name in (
        "visual_style",
        "palette",
        "shot_style",
        "topics",
        "tone",
        "content_formats",
    ):
        candidate_values = _known_values(candidate_card, field_name)
        reference_values = set(_known_values(reference_card, field_name))
        # Sorting makes identical input produce byte-stable explanations.
        shared.extend(candidate_values[key] for key in sorted(candidate_values.keys() & reference_values))
    return shared


class StructuredFallbackMatcher:
    """Compare structured cards without asking an LLM for a total score."""

    @staticmethod
    def match(
        candidate: Profile,
        candidate_card: dict[str, Any],
        seed_profiles: list[Profile],
        seed_cards: list[dict[str, Any]],
        *,
        allowed_post_urls: list[str],
        platform_risks: list[str],
    ) -> dict[str, Any]:
        best_profile: Profile | None = None
        best_card: dict[str, Any] | None = None
        best_parts: dict[str, float] = {}
        best_available: set[str] = set()
        best_total = -1.0

        for profile, card in zip(seed_profiles, seed_cards):
            parts = {name: _category_similarity(candidate_card, card, fields) for name, fields in FIELD_GROUPS.items()}
            available = _available_groups(candidate_card, card)
            denominator = sum(GROUP_WEIGHTS[name] for name in available) or 1.0
            total = sum(parts[name] * GROUP_WEIGHTS[name] for name in available) / denominator
            if total > best_total:
                best_profile = profile
                best_card = card
                best_parts = parts
                best_available = available
                best_total = total

        topics = set(_known_values(candidate_card, "topics"))
        product_fit = "confirmed" if topics & {"fashion", "try_on"} else "uncertain"
        shared = _shared_signals(candidate_card, best_card)
        personalization_hook = (
            "В последних публикациях автор показывает образы и fashion-контент." if product_fit == "confirmed" else ""
        )
        evidence_post_urls = allowed_post_urls[:1] if product_fit == "confirmed" else []
        evidence_items = build_evidence_items(
            candidate,
            facts=shared[:5] or [candidate_card.get("summary", "")],
            post_urls=evidence_post_urls,
            confidence=candidate_card.get("confidence", 0.3),
            personalization_hook=personalization_hook,
        )
        calculated = deterministic_candidate_score(
            {name: value * 100 for name, value in best_parts.items()},
            product_fit=product_fit,
            candidate_confidence=candidate_card.get("confidence", 0.3),
            judge_confidence=candidate_card.get("confidence", 0.3),
            evidence_count=len(evidence_items),
            available_components=best_available,
        )
        engagement = metric_engagement(candidate)
        nearest = f"@{best_profile.username}" if best_profile else "@UNKNOWN"
        reason = (
            f"Структурное сходство с @{best_profile.username}: {', '.join(shared[:4])}"
            if best_profile and shared
            else "Недостаточно структурированных совпадений"
        )
        return CandidateMatch.model_validate(
            {
                **calculated,
                "nearest_reference": nearest,
                "reason": reason,
                "engagement_rate_median": (round(engagement * 100, 2) if engagement is not None else "UNKNOWN"),
                "evidence": shared[:5] or [candidate_card.get("summary", "UNKNOWN")],
                "risks": list(candidate_card.get("risks", [])) + platform_risks,
                "product_fit": product_fit,
                "product_fit_reason": (
                    "В карточке подтверждён fashion/try-on контент"
                    if product_fit == "confirmed"
                    else "Нет достаточно конкретного подтверждения совместимости с женской одеждой"
                ),
                "personalization_hook": personalization_hook,
                "evidence_post_urls": evidence_post_urls,
                "evidence_items": evidence_items,
                "match_mode": "structured_fallback",
            }
        ).model_dump(mode="json")
