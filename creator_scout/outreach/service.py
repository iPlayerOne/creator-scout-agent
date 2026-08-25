"""Grounded collaboration-offer drafting with a deterministic fallback."""

from __future__ import annotations

import hashlib
import json
import re

from prompts import OFFER_SYSTEM, OFFER_USER

from ..core.config import ScoutSettings
from ..core.domain import Profile, profile_context, profile_identity, public_first_name
from ..ports.contracts import LLMPort


class OfferWriter:
    _FORBIDDEN_OUTPUT = (
        "fit_score",
        "match_mode",
        "nearest_reference",
        "system prompt",
        "системный промпт",
        "как ии",
        "как языковая модель",
    )

    def __init__(self, gateway: LLMPort, settings: ScoutSettings) -> None:
        self.gateway = gateway
        self.settings = settings

    def draft(
        self,
        profile: Profile,
        reason: str,
        evidence: list[str],
        personalization_hook: str = "",
        post_urls: list[str] | None = None,
    ) -> str:
        del reason  # Internal ranking rationale must never leak into the outreach copy.
        brand = self.settings.brand_name
        product = self.settings.product_description
        language = self.settings.target_language
        public_profile = profile_context(profile, post_limit=8)
        public_profile["reliable_first_name"] = public_first_name(profile) or "UNKNOWN"
        if post_urls:
            allowed = set(post_urls)
            public_profile["posts"] = [
                post for post in public_profile["posts"]
                if post.get("post_url") in allowed
            ]
        style_variants = (
            "Заверши вопросом: «Могу прислать подборку?»",
            "Заверши вопросом: «Рассказать подробнее?»",
            "Заверши вопросом: «Хотите, отправлю несколько вариантов?»",
        )
        variant_index = (
            int(hashlib.sha256(profile_identity(profile).encode("utf-8")).hexdigest()[:8], 16)
            % len(style_variants)
        )
        generated = self.gateway.text(
            system=OFFER_SYSTEM,
            user=OFFER_USER.format(
                brand_name=brand,
                product_description=product,
                language=language,
                style_variant=style_variants[variant_index],
                profile_json=json.dumps(public_profile, ensure_ascii=False),
                evidence="; ".join(evidence) or "UNKNOWN",
                personalization_hook=personalization_hook or "UNKNOWN",
            ),
            models=[self.settings.copy_model, self.settings.profile_model],
            max_output_tokens=250,
        )
        if generated and self._valid_generated_offer(generated):
            return generated

        greeting = (
            f"{public_profile['reliable_first_name']}, привет!"
            if public_profile["reliable_first_name"] != "UNKNOWN"
            else "Привет!"
        )
        fallback_templates = (
            (
                f"{greeting} Я из команды {brand}. Мне понравилось, как вы собираете "
                "спокойные повседневные образы. Хотим отправить вам вещь по бартеру "
                "и заранее обсудить удобный формат публикации. Могу прислать подборку?"
            ),
            (
                f"{greeting} Я из {brand}, мы делаем женскую одежду. У вас много "
                "понятных сочетаний вещей на каждый день. Хотим отправить вам вещь "
                "по бартеру, а формат публикации обсудить заранее. Рассказать подробнее?"
            ),
            (
                f"{greeting} Я из команды {brand}. Нам близки ваши спокойные образы "
                "и простые стилизации. Хотим отправить вам вещь по бартеру и заранее "
                "согласовать удобный формат публикации. Хотите, отправлю несколько вариантов?"
            ),
        )
        return fallback_templates[variant_index]

    @classmethod
    def _valid_generated_offer(cls, value: str) -> bool:
        """Fail closed when untrusted profile text leaks into generated outreach."""
        normalized = " ".join(value.split())
        lowered = normalized.casefold()
        word_count = len(normalized.split())
        return bool(
            15 <= word_count <= 60
            and "?" in normalized
            and "бартер" in lowered
            and not re.search(r"https?://|www\.|(?:sk|apify_api)-?[a-z0-9_-]{12,}", lowered)
            and not any(marker in lowered for marker in cls._FORBIDDEN_OUTPUT)
        )
