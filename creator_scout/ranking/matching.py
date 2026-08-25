"""Candidate-to-reference semantic matching and deterministic fallback."""

from __future__ import annotations

import json
import re
from typing import Any

from prompts import MATCH_SYSTEM, MATCH_USER

from ..core.domain import Profile, metric_engagement, profile_context
from ..core.schemas import MATCH_SCHEMA
from ..ports.contracts import LLMPort
from .contracts import CandidateMatch
from .evidence import build_evidence_items
from .fallback import StructuredFallbackMatcher
from .scoring import deterministic_candidate_score


class CandidateMatcher:
    _GENERIC_SIGNALS = {
        "fashion",
        "lifestyle",
        "style",
        "мода",
        "стиль",
        "образы",
        "reels",
        "posts",
        "reels/posts",
        "контент",
        "блог",
    }

    def __init__(
        self,
        gateway: LLMPort,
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
    def _validated(payload: dict[str, Any]) -> dict[str, Any]:
        return CandidateMatch.model_validate(payload).model_dump(mode="json")

    @classmethod
    def _specific_signals(
        cls,
        card: dict[str, Any],
        model_signals: list[Any],
    ) -> list[str]:
        """Turn broad model labels into concise, inspectable profile traits."""
        signals: list[str] = []
        for value in model_signals:
            signal = str(value).strip()
            normalized = signal.casefold().strip(" .,:;-/")
            if not signal or normalized in cls._GENERIC_SIGNALS or "unknown" in normalized:
                continue
            if signal not in signals:
                signals.append(signal[:160])
        labelled_fields = (
            ("визуал", "visual_style"),
            ("палитра", "palette"),
            ("съёмка", "shot_style"),
            ("монтаж", "editing_style"),
            ("формат", "content_formats"),
        )
        for label, field_name in labelled_fields:
            for raw in card.get(field_name, [])[:2]:
                value = str(raw).strip()
                normalized = value.casefold().strip(" .,:;-/")
                if not value or normalized in cls._GENERIC_SIGNALS or "unknown" in normalized:
                    continue
                signal = f"{label}: {value}"[:160]
                if signal not in signals:
                    signals.append(signal)
                break
            if len(signals) >= 5:
                break
        if len(signals) < 2:
            for raw in card.get("product_role_evidence", []):
                value = str(raw).strip()
                if value and "unknown" not in value.casefold() and value not in signals:
                    signals.append(value[:160])
                if len(signals) >= 3:
                    break
        return signals[:5]

    def semantic_match(
        self,
        candidate: Profile,
        candidate_card: dict[str, Any],
        seed_profiles: list[Profile],
        seed_cards: list[dict[str, Any]],
    ) -> dict[str, Any]:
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
            shared = self._specific_signals(candidate_card, list(result.get("shared_signals", [])))
            evidence_post_urls = [
                str(url) for url in result.get("evidence_post_urls", []) if str(url) in allowed_post_urls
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
                product_fit_reason = "Визуальный анализ подтвердил показ или стилизацию одежды: " + role_evidence[0]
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
            return self._validated(
                {
                    **calculated,
                    "nearest_reference": f"@{nearest}" if nearest else "@UNKNOWN",
                    "reason": (
                        f"Похож на @{nearest}: " + "; ".join(shared[:4])
                        if nearest and shared
                        else str(result.get("reason") or "Недостаточно конкретных признаков сходства")
                    ),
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
            )

        return StructuredFallbackMatcher.match(
            candidate,
            candidate_card,
            seed_profiles,
            seed_cards,
            allowed_post_urls=allowed_post_urls_ordered,
            platform_risks=platform_risks,
        )
