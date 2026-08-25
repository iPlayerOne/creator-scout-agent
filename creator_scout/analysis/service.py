"""AI-assisted extraction of one typed profile card."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from pydantic import ValidationError

from prompts import (
    PROFILE_ANALYSIS_SYSTEM,
    PROFILE_ANALYSIS_USER,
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
from ..core.schemas import PROFILE_CARD_SCHEMA
from ..infrastructure.cache import Cache, make_contact_sheet
from ..infrastructure.llm import LLMGateway
from ..infrastructure.usage import UsageLedger
from ..ports.contracts import LLMPort
from .contracts import ProfileCard

TOPIC_WORDS = {
    "fashion": ("fashion", "style", "outfit", "look", "одеж", "образ", "гардероб", "мода"),
    # "обзор" alone is intentionally excluded: restaurant, travel and
    # technology reviews must not become clothing try-on evidence.
    "try_on": ("try on", "try-on", "примерк", "распаков", "покупк"),
    "marketplace": ("wildberries", "wb", "ozon", "вайлдберриз", "озон"),
    "beauty": ("beauty", "makeup", "skincare", "космет", "макияж", "уход"),
    "lifestyle": ("lifestyle", "daily", "влог", "жизн"),
}


class ProfileAnalyzer:
    def __init__(
        self,
        target_languages: str = "ru",
        target_geography: str = "UNKNOWN",
        settings: ScoutSettings | None = None,
        usage: UsageLedger | None = None,
        cache: Cache | None = None,
        gateway: LLMPort | None = None,
    ) -> None:
        self.settings = settings or ScoutSettings.from_env()
        self.api_key = self.settings.openai_api_key
        self.model = self.settings.profile_model
        self.target_languages = target_languages
        self.target_geography = target_geography
        self.gateway = gateway or LLMGateway(self.settings, usage, cache)

    @property
    def client(self) -> Any | None:
        """Compatibility access to the underlying SDK client."""
        return self.gateway.client

    @client.setter
    def client(self, value: Any | None) -> None:
        self.gateway.client = value

    def profile_card_signature(self) -> str:
        """Invalidate semantic cards when their model contract changes."""
        payload = {
            "version": 2,
            "profile_model": self.model,
            "product_description": self.settings.product_description,
            "system_prompt": PROFILE_ANALYSIS_SYSTEM,
            "user_prompt": PROFILE_ANALYSIS_USER,
            "schema": PROFILE_CARD_SCHEMA,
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
        analysis_signature = self.profile_card_signature()
        cache_is_current = (
            cached
            and cached.get("_content_fingerprint") == content_fingerprint
            and cached.get("_analysis_signature") == analysis_signature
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
                # Historical visual traits remain inspectable, but a missing
                # current artifact cannot satisfy the live evidence gate.
                cached["visual_evidence_count"] = 0
                cached["_product_role_vision"] = False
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
            if vision and not image_path.exists():
                current["visual_evidence_count"] = 0
                current["_product_role_vision"] = False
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
            try:
                result = ProfileCard.model_validate(result).model_dump(mode="json")
            except ValidationError:
                result = None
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
            result["_analysis_signature"] = analysis_signature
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
        fallback = ProfileCard.model_validate({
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
        }).model_dump(mode="json")
        fallback["_content_fingerprint"] = content_fingerprint
        fallback["_analysis_signature"] = analysis_signature
        fallback["_product_role_vision"] = False
        cache.save_card(cache_key, fallback)
        return fallback
