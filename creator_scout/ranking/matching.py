"""Candidate-to-reference semantic matching and deterministic fallback."""

from __future__ import annotations

import json
import re
import statistics
from typing import Any

from prompts import MATCH_SYSTEM, MATCH_USER

from ..core.domain import Profile, metric_engagement, profile_context
from ..core.schemas import MATCH_SCHEMA
from ..infrastructure.llm import LLMGateway
from .evidence import build_evidence_items
from .scoring import deterministic_candidate_score


class CandidateMatcher:
    def __init__(
        self,
        gateway: LLMGateway,
        *,
        target_languages: str,
        target_geography: str,
        judge_model: str,
    ) -> None:
        self.gateway = gateway
        self.target_languages = target_languages
        self.target_geography = target_geography
        self.judge_model = judge_model

    @staticmethod
    def _category_similarity(left: dict[str, Any], right: dict[str, Any], fields: list[str]) -> float:
        scores = []
        for field_name in fields:
            a = {str(item).strip().casefold() for item in left.get(field_name, []) if str(item).strip() and "unknown" not in str(item).casefold()}
            b = {str(item).strip().casefold() for item in right.get(field_name, []) if str(item).strip() and "unknown" not in str(item).casefold()}
            if a and b:
                scores.append(len(a & b) / len(a | b))
        return statistics.mean(scores) if scores else 0.0

    def semantic_match(self, candidate: Profile, candidate_card: dict[str, Any], seed_profiles: list[Profile], seed_cards: list[dict[str, Any]]) -> dict[str, Any]:
        candidate_payload = {
            "platform": candidate.platform,
            "username": candidate.username,
            "card": candidate_card,
            "recent_posts": profile_context(candidate, post_limit=8)["posts"],
        }
        references = [
            {"platform": profile.platform, "username": profile.username, "card": card}
            for profile, card in zip(seed_profiles, seed_cards)
        ]
        result = self.gateway.json(
            MATCH_SYSTEM,
            MATCH_USER.format(
                candidate_json=json.dumps(candidate_payload, ensure_ascii=False),
                references_json=json.dumps(references, ensure_ascii=False),
                target_languages=self.target_languages,
                target_geography=self.target_geography,
            ),
            "candidate_match",
            MATCH_SCHEMA,
            model=self.judge_model,
        )
        engagement = metric_engagement(candidate)
        platform_risks = {
            "youtube": ["Контакт автора может быть доступен только в описании канала или медиаките"],
            "telegram": ["Нужно вручную проверить публичный контакт владельца канала"],
        }.get(candidate.platform, [])

        def allowed_evidence_url(value: str) -> bool:
            if candidate.platform == "instagram":
                return bool(re.fullmatch(r"https://www\.instagram\.com/(?:p|reel)/[A-Za-z0-9_-]+/?", value))
            if candidate.platform == "youtube":
                return bool(re.fullmatch(r"https://www\.youtube\.com/shorts/[A-Za-z0-9_-]+/?", value))
            if candidate.platform == "telegram":
                return bool(re.fullmatch(r"https://t\.me/[A-Za-z0-9_]+/\d+/?", value))
            return False

        allowed_post_urls_ordered = [
            str(post.get("url"))
            for post in candidate.latest_posts[:8]
            if allowed_evidence_url(str(post.get("url") or ""))
        ]
        allowed_post_urls = set(allowed_post_urls_ordered)
        if result:
            nearest = str(result.get("nearest_reference", "")).lstrip("@").lower()
            valid_references = {profile.username for profile in seed_profiles}
            if nearest not in valid_references:
                nearest = ""
            judge_confidence = max(0.0, min(1.0, float(result.get("confidence", 0))))
            shared = [str(item) for item in result.get("shared_signals", [])][:5]
            evidence_post_urls = [
                str(url) for url in result.get("evidence_post_urls", [])
                if str(url) in allowed_post_urls
            ][:2]
            product_fit = str(result.get("product_fit", "uncertain"))
            product_fit_reason = str(result.get("product_fit_reason", ""))
            personalization_hook = str(result.get("personalization_hook", ""))
            role = str(candidate_card.get("product_role", "unknown"))
            role_evidence = [
                str(item).strip()
                for item in candidate_card.get("product_role_evidence", [])
                if str(item).strip() and "unknown" not in str(item).casefold()
            ]
            # Product role was already established from both text and vision.
            # Do not let a second LLM gate reject the same evidence merely
            # because the latest caption does not spell out the garment.
            if (
                product_fit != "confirmed"
                and role in {"wearer", "stylist_reviewer"}
                and role_evidence
                and allowed_post_urls_ordered
            ):
                product_fit = "confirmed"
                product_fit_reason = (
                    "Визуальный анализ подтвердил показ или стилизацию одежды: "
                    + role_evidence[0]
                )
                evidence_post_urls = evidence_post_urls or allowed_post_urls_ordered[:1]
                personalization_hook = personalization_hook or role_evidence[0]
            evidence_items = build_evidence_items(
                candidate,
                facts=shared or role_evidence or [candidate_card.get("summary", "")],
                post_urls=evidence_post_urls,
                confidence=judge_confidence,
                personalization_hook=personalization_hook,
            )
            calculated = deterministic_candidate_score(
                {
                    "visual": result.get("visual_score"),
                    "content": result.get("content_score"),
                    "tone": result.get("tone_score"),
                    "audience": result.get("audience_score"),
                },
                product_fit=product_fit,
                candidate_confidence=candidate_card.get("confidence", 0.3),
                judge_confidence=judge_confidence,
                evidence_count=len(evidence_items),
            )
            return {
                **calculated,
                "nearest_reference": f"@{nearest}" if nearest else "@UNKNOWN",
                "reason": str(result.get("reason") or ("Общие признаки: " + ", ".join(shared))),
                "engagement_rate_median": round(engagement * 100, 2) if engagement is not None else "UNKNOWN",
                "evidence": shared or [candidate_card.get("summary", "UNKNOWN")],
                "risks": list(result.get("risks", [])) + list(candidate_card.get("risks", [])) + platform_risks,
                "product_fit": product_fit,
                "product_fit_reason": product_fit_reason,
                "personalization_hook": personalization_hook,
                "evidence_post_urls": evidence_post_urls,
                "evidence_items": evidence_items,
                "match_mode": "llm_semantic",
            }

        # Structured fallback compares whole categories, not loose words.
        field_groups = {
            "visual": ["visual_style", "palette", "shot_style", "editing_style"],
            "content": ["topics", "content_formats"],
            "tone": ["tone"],
            "audience": ["audience_signals", "language_signals", "geography_signals"],
        }
        group_weights = {"visual": 0.40, "content": 0.30, "tone": 0.15, "audience": 0.15}
        best_profile: Profile | None = None
        best_card: dict[str, Any] | None = None
        best_parts: dict[str, float] = {}
        best_available: set[str] = set()
        best_total = -1.0
        for profile, card in zip(seed_profiles, seed_cards):
            parts = {
                name: self._category_similarity(candidate_card, card, fields)
                for name, fields in field_groups.items()
            }
            available = {
                name for name, fields in field_groups.items()
                if any(
                    candidate_card.get(field_name)
                    and card.get(field_name)
                    and not all("unknown" in str(item).casefold() for item in candidate_card.get(field_name, []))
                    and not all("unknown" in str(item).casefold() for item in card.get(field_name, []))
                    for field_name in fields
                )
            }
            denominator = sum(group_weights[name] for name in available) or 1.0
            total = sum(parts[name] * group_weights[name] for name in available) / denominator
            if total > best_total:
                best_profile, best_card, best_parts, best_available, best_total = profile, card, parts, available, total
        topic_signals = {
            str(topic).strip().casefold()
            for topic in candidate_card.get("topics", [])
        }
        product_fit = "confirmed" if topic_signals & {"fashion", "try_on"} else "uncertain"
        shared = []
        if best_card:
            for field_name in ("visual_style", "palette", "shot_style", "topics", "tone", "content_formats"):
                values = {
                    str(item).strip().casefold(): str(item).strip()
                    for item in candidate_card.get(field_name, [])
                    if str(item).strip() and "unknown" not in str(item).casefold()
                }
                reference_values = {
                    str(item).strip().casefold()
                    for item in best_card.get(field_name, [])
                    if str(item).strip() and "unknown" not in str(item).casefold()
                }
                # A set intersection has process-dependent iteration order.
                # Sort it so identical input produces byte-stable explanations.
                shared.extend(values[key] for key in sorted(values.keys() & reference_values))
        personalization_hook = (
            "В последних публикациях автор показывает образы и fashion-контент."
            if product_fit == "confirmed" else ""
        )
        evidence_post_urls = allowed_post_urls_ordered[:1] if product_fit == "confirmed" else []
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
        return {
            **calculated,
            "nearest_reference": f"@{best_profile.username}" if best_profile else "@UNKNOWN",
            "reason": f"Структурное сходство с @{best_profile.username}: {', '.join(shared[:4])}" if best_profile and shared else "Недостаточно структурированных совпадений",
            "engagement_rate_median": round(engagement * 100, 2) if engagement is not None else "UNKNOWN",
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
