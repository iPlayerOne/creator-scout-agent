"""Reference curation and portrait construction, separate from profile analysis."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from typing import Any

from prompts import PORTRAIT_SYSTEM, PORTRAIT_USER, SEED_CURATION_SYSTEM, SEED_CURATION_USER

from ..core.domain import Profile
from ..core.schemas import PORTRAIT_SCHEMA, SEED_CURATION_SCHEMA
from ..ports.contracts import LLMPort
from .contracts import CreatorPortrait


def _signature(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class ReferenceCurator:
    def __init__(self, gateway: LLMPort, *, judge_model: str) -> None:
        self.gateway = gateway
        self.judge_model = judge_model

    def signature(self) -> str:
        return _signature({
            "model": self.judge_model,
            "system_prompt": SEED_CURATION_SYSTEM,
            "user_prompt": SEED_CURATION_USER,
            "schema": SEED_CURATION_SCHEMA,
        })

    def curate(
        self,
        profiles: list[Profile],
        cards: list[dict[str, Any]],
    ) -> tuple[list[bool], list[str], str]:
        if len(profiles) < 5:
            included = [
                card.get("account_type") == "creator" and card.get("include_in_portrait", False)
                for card in cards
            ]
            reasons = [
                ""
                if include
                else str(card.get("exclusion_reason") or f"Тип аккаунта: {card.get('account_type', 'unknown')}")
                for include, card in zip(included, cards)
            ]
            return (
                included,
                reasons,
                "Малая база: кластерные выбросы не исключались, применена только классификация типа аккаунта.",
            )
        records = [
            {
                "username": profile.username,
                "account_type": card.get("account_type"),
                "summary": card.get("summary"),
                "visual_style": card.get("visual_style", []),
                "topics": card.get("topics", []),
                "tone": card.get("tone", []),
                "content_formats": card.get("content_formats", []),
            }
            for profile, card in zip(profiles, cards)
        ]
        result = self.gateway.json(
            SEED_CURATION_SYSTEM,
            SEED_CURATION_USER.format(records_json=json.dumps(records, ensure_ascii=False)),
            "seed_curation",
            SEED_CURATION_SCHEMA,
            model=self.judge_model,
        )
        if result:
            excluded_by_username = {
                item["username"].lower(): item
                for item in result.get("excluded", [])
                if isinstance(item, dict) and item.get("username")
            }
            included, reasons = [], []
            for profile, card in zip(profiles, cards):
                exclusion = excluded_by_username.get(profile.username)
                base_allowed = card.get("account_type") == "creator" and card.get("include_in_portrait", False)
                included.append(bool(base_allowed and exclusion is None))
                reasons.append(
                    str(exclusion.get("reason", ""))
                    if exclusion
                    else str(card.get("exclusion_reason") or "")
                )
            return included, reasons, str(result.get("dominant_cluster_summary", ""))
        included = [
            card.get("account_type") == "creator" and card.get("include_in_portrait", False)
            for card in cards
        ]
        reasons = [
            ""
            if include
            else str(card.get("exclusion_reason") or f"Тип аккаунта: {card.get('account_type', 'unknown')}")
            for include, card in zip(included, cards)
        ]
        return included, reasons, "Fallback: включены карточки, классифицированные как creator."


class PortraitBuilder:
    def __init__(
        self,
        gateway: LLMPort,
        *,
        judge_model: str,
        target_languages: str,
        target_geography: str,
    ) -> None:
        self.gateway = gateway
        self.judge_model = judge_model
        self.target_languages = target_languages
        self.target_geography = target_geography

    def signature(self) -> str:
        return _signature({
            "model": self.judge_model,
            "target_languages": self.target_languages,
            "target_geography": self.target_geography,
            "system_prompt": PORTRAIT_SYSTEM,
            "user_prompt": PORTRAIT_USER,
            "schema": PORTRAIT_SCHEMA,
        })

    def build(self, cards: list[dict[str, Any]]) -> dict[str, Any]:
        result = self.gateway.json(
            PORTRAIT_SYSTEM,
            PORTRAIT_USER.format(
                cards_json=json.dumps(cards, ensure_ascii=False),
                target_languages=self.target_languages,
                target_geography=self.target_geography,
            ),
            "portrait",
            PORTRAIT_SCHEMA,
            model=self.judge_model,
        )
        if result:
            result["analysis_mode"] = "llm"
            return CreatorPortrait.model_validate(result).model_dump(mode="json")
        topic_counts = Counter(
            topic
            for card in cards
            for topic in card.get("topics", [])
            if topic != "UNKNOWN"
        )
        core = [
            topic
            for topic, count in topic_counts.most_common(5)
            if count >= max(1, len(cards) // 3)
        ]
        return CreatorPortrait.model_validate({
            "core_signals": core or ["Недостаточно данных"],
            "optional_signals": ["публичный активный профиль", "доступные последние публикации"],
            "anti_signals": [
                "корпоративный аккаунт",
                "закрытый/неактивный профиль",
                "нет подтверждённых данных",
            ],
            "search_terms": core[:5],
            "summary": "Портрет построен эвристически: для надёжной оценки визуала добавьте OPENAI_API_KEY.",
            "confidence": 0.3,
            "analysis_mode": "heuristic_fallback",
        }).model_dump(mode="json")
