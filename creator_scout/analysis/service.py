"""AI-assisted profile analysis and reference portrait facade."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from typing import Any

from prompts import (
    PORTRAIT_SYSTEM,
    PORTRAIT_USER,
    PROFILE_ANALYSIS_SYSTEM,
    PROFILE_ANALYSIS_USER,
    SEED_CURATION_SYSTEM,
    SEED_CURATION_USER,
)

from ..core.config import ScoutSettings
from ..core.domain import (
    Profile,
    metric_engagement,
    post_text,
    profile_cache_key,
    profile_content_fingerprint,
    profile_context,
)
from ..core.schemas import PORTRAIT_SCHEMA, PROFILE_CARD_SCHEMA, SEED_CURATION_SCHEMA
from ..infrastructure.cache import Cache, make_contact_sheet
from ..infrastructure.llm import LLMGateway
from ..outreach.service import OfferWriter
from ..ranking.matching import CandidateMatcher

TOPIC_WORDS = {
    "fashion": ("fashion", "style", "outfit", "look", "одеж", "образ", "гардероб", "мода"),
    # "обзор" alone is intentionally excluded: restaurant, travel and
    # technology reviews must not become clothing try-on evidence.
    "try_on": ("try on", "try-on", "примерк", "распаков", "покупк"),
    "marketplace": ("wildberries", "wb", "ozon", "вайлдберриз", "озон"),
    "beauty": ("beauty", "makeup", "skincare", "космет", "макияж", "уход"),
    "lifestyle": ("lifestyle", "daily", "влог", "жизн"),
}


class Analyzer:
    def __init__(
        self,
        target_languages: str = "ru",
        target_geography: str = "UNKNOWN",
        settings: ScoutSettings | None = None,
    ) -> None:
        self.settings = settings or ScoutSettings.from_env()
        self.api_key = self.settings.openai_api_key
        self.model = self.settings.profile_model
        self.judge_model = self.settings.judge_model
        self.copy_model = self.settings.copy_model
        self.target_languages = target_languages
        self.target_geography = target_geography
        self.gateway = LLMGateway(self.settings)
        self.matcher = CandidateMatcher(
            self.gateway,
            target_languages=target_languages,
            target_geography=target_geography,
            judge_model=self.judge_model,
        )
        self.offer_writer = OfferWriter(self.gateway, self.settings)

    @property
    def client(self) -> Any | None:
        """Compatibility access to the underlying SDK client."""
        return self.gateway.client

    @client.setter
    def client(self, value: Any | None) -> None:
        self.gateway.client = value

    def reference_analysis_signature(self) -> str:
        """Version cached reference judgments by every semantic input."""
        payload = {
            "profile_model": self.model,
            "target_languages": self.target_languages,
            "target_geography": self.target_geography,
            "product_description": self.settings.product_description,
            "prompts": [
                PROFILE_ANALYSIS_SYSTEM,
                PROFILE_ANALYSIS_USER,
                SEED_CURATION_SYSTEM,
                SEED_CURATION_USER,
                PORTRAIT_SYSTEM,
                PORTRAIT_USER,
            ],
            "schemas": [PROFILE_CARD_SCHEMA, SEED_CURATION_SCHEMA, PORTRAIT_SCHEMA],
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _call_json(
        self,
        system: str,
        user: str,
        schema_name: str,
        schema: dict[str, Any],
        image_urls: list[str] | None = None,
        model: str | None = None,
    ) -> dict[str, Any] | None:
        return self.gateway.json(
            system,
            user,
            schema_name,
            schema,
            image_urls=image_urls,
            model=model,
        )

    def profile_card(
        self,
        profile: Profile,
        cache: Cache,
        vision: bool = True,
        product_role_vision: bool = False,
    ) -> dict[str, Any]:
        cache_key = profile_cache_key(profile)
        cached = cache.load_card(cache_key)
        content_fingerprint = profile_content_fingerprint(profile)
        cache_is_current = (
            cached
            and cached.get("_content_fingerprint") == content_fingerprint
            and all(field in cached for field in PROFILE_CARD_SCHEMA["required"])
        )
        image_path = cache.images / f"{cache_key}.jpg"
        if cache_is_current and vision and not image_path.exists() and cached.get("_image_restore_failed") is not True:
            # A card and its visual artifact have different lifetimes. Rebuild
            # the missing public preview without paying for another LLM call.
            _image_url, visual_count = make_contact_sheet(profile, cache)
            if visual_count:
                cached = dict(cached)
                cached["visual_evidence_count"] = visual_count
                cache.save_card(cache_key, cached)
            else:
                cached = dict(cached)
                cached["_image_restore_failed"] = True
                cache.save_card(cache_key, cached)
        if (
            cache_is_current
            and (
                not vision or cached.get("analysis_mode") == "llm_vision" or cached.get("_image_restore_failed") is True
            )
            and (
                not product_role_vision
                or cached.get("_product_role_vision") is True
                or cached.get("_image_restore_failed") is True
            )
        ):
            current = dict(cached)
            engagement = metric_engagement(profile)
            current["engagement_median_pct"] = round(engagement * 100, 2) if engagement is not None else "UNKNOWN"
            return current
        context = profile_context(profile)
        # Schema upgrades should not re-send 31 existing contact sheets. Ask
        # the model only for the new classification fields, then keep the
        # already verified visual observations from the old card.
        migrating_cached_card = bool(
            cached and not all(field in cached for field in PROFILE_CARD_SCHEMA["required"]) and not product_role_vision
        )
        if cached and cached.get("_content_fingerprint") != content_fingerprint:
            (cache.images / f"{cache_key}.jpg").unlink(missing_ok=True)
        image_url, visual_count = (
            (None, int(cached.get("visual_evidence_count", 0)))
            if migrating_cached_card
            else (make_contact_sheet(profile, cache) if vision else (None, 0))
        )
        result = self._call_json(
            PROFILE_ANALYSIS_SYSTEM,
            PROFILE_ANALYSIS_USER.format(
                profile_json=json.dumps(context, ensure_ascii=False),
                product_description=self.settings.product_description,
            ),
            "profile_card",
            PROFILE_CARD_SCHEMA,
            [image_url] if image_url else [],
        )
        if result:
            if migrating_cached_card:
                for field_name in ("visual_style", "palette", "shot_style", "editing_style"):
                    if cached.get(field_name):
                        result[field_name] = cached[field_name]
                result["analysis_mode"] = cached.get("analysis_mode", "llm_text")
            else:
                result["analysis_mode"] = "llm_vision" if image_url else "llm_text"
            result["visual_evidence_count"] = visual_count
            result["engagement_median_pct"] = (
                round((metric_engagement(profile) or 0) * 100, 2)
                if metric_engagement(profile) is not None
                else "UNKNOWN"
            )
            result["_content_fingerprint"] = content_fingerprint
            result["_product_role_vision"] = bool(image_url) or bool(cached and cached.get("_product_role_vision"))
            cache.save_card(cache_key, result)
            return result
        corpus = " ".join([profile.bio] + [post_text(post) for post in profile.latest_posts]).lower()
        topics = [topic for topic, words in TOPIC_WORDS.items() if any(word in corpus for word in words)] or ["UNKNOWN"]
        # A creator may review an order or mention delivery; those words alone
        # are not enough to label the account as a shop.
        business_words = (
            "official store",
            "официальный магазин",
            "интернет-магазин",
            "shop online",
            "brand account",
            "аккаунт бренда",
        )
        looks_commercial = any(word in corpus for word in business_words)
        fashion_role = (
            "wearer" if any(word in corpus for word in TOPIC_WORDS["fashion"] + TOPIC_WORDS["try_on"]) else "unknown"
        )
        return {
            "visual_style": ["UNKNOWN: requires image data"],
            "palette": ["UNKNOWN"],
            "shot_style": ["UNKNOWN"],
            "editing_style": ["UNKNOWN"],
            "tone": ["practical" if any(word in corpus for word in ("чест", "обзор", "review")) else "UNKNOWN"],
            "topics": topics,
            "content_formats": ["reels/posts" if profile.latest_posts else "UNKNOWN"],
            "audience_signals": ["Russian language" if re.search("[а-яё]", corpus) else "UNKNOWN"],
            "risks": ["Heuristic fallback: visual assessment not confirmed"],
            "account_type": "shop" if looks_commercial else "creator",
            "include_in_portrait": not looks_commercial,
            "exclusion_reason": "Похож на магазин/бренд по bio" if looks_commercial else "",
            "language_signals": ["ru" if re.search("[а-яё]", corpus) else "UNKNOWN"],
            "geography_signals": ["UNKNOWN"],
            "product_role": fashion_role,
            "product_role_evidence": (
                ["В тексте профиля есть fashion/try-on сигналы"] if fashion_role == "wearer" else ["UNKNOWN"]
            ),
            "summary": f"Публичный профиль {profile.username}; темы: {', '.join(topics)}.",
            "confidence": 0.35,
            "analysis_mode": "heuristic_fallback",
            "visual_evidence_count": visual_count,
            "engagement_median_pct": round((metric_engagement(profile) or 0) * 100, 2)
            if metric_engagement(profile) is not None
            else "UNKNOWN",
        }

    def curate_references(
        self, profiles: list[Profile], cards: list[dict[str, Any]]
    ) -> tuple[list[bool], list[str], str]:
        if len(profiles) < 5:
            included = [
                card.get("account_type") == "creator" and card.get("include_in_portrait", False) for card in cards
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
        result = self._call_json(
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
                    str(exclusion.get("reason", "")) if exclusion else str(card.get("exclusion_reason") or "")
                )
            return included, reasons, str(result.get("dominant_cluster_summary", ""))
        included = [card.get("account_type") == "creator" and card.get("include_in_portrait", False) for card in cards]
        reasons = [
            ""
            if include
            else str(card.get("exclusion_reason") or f"Тип аккаунта: {card.get('account_type', 'unknown')}")
            for include, card in zip(included, cards)
        ]
        return included, reasons, "Fallback: включены карточки, классифицированные как creator."

    def portrait(self, cards: list[dict[str, Any]]) -> dict[str, Any]:
        result = self._call_json(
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
            return result
        topic_counts = Counter(topic for card in cards for topic in card.get("topics", []) if topic != "UNKNOWN")
        core = [topic for topic, count in topic_counts.most_common(5) if count >= max(1, len(cards) // 3)]
        return {
            "core_signals": core or ["Недостаточно данных"],
            "optional_signals": ["публичный активный профиль", "доступные последние публикации"],
            "anti_signals": ["корпоративный аккаунт", "закрытый/неактивный профиль", "нет подтверждённых данных"],
            "search_terms": core[:5],
            "summary": "Портрет построен эвристически: для надёжной оценки визуала добавьте OPENAI_API_KEY.",
            "confidence": 0.3,
            "analysis_mode": "heuristic_fallback",
        }

    def semantic_match(
        self,
        candidate: Profile,
        candidate_card: dict[str, Any],
        seed_profiles: list[Profile],
        seed_cards: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return self.matcher.semantic_match(
            candidate,
            candidate_card,
            seed_profiles,
            seed_cards,
        )

    def offer(
        self,
        profile: Profile,
        reason: str,
        evidence: list[str],
        personalization_hook: str = "",
        post_urls: list[str] | None = None,
    ) -> str:
        return self.offer_writer.draft(
            profile,
            reason,
            evidence,
            personalization_hook,
            post_urls,
        )
