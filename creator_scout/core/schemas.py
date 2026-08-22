"""Strict structured-output contracts for the LLM boundary."""

PROFILE_CARD_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "visual_style": {"type": "array", "items": {"type": "string"}},
        "palette": {"type": "array", "items": {"type": "string"}},
        "shot_style": {"type": "array", "items": {"type": "string"}},
        "editing_style": {"type": "array", "items": {"type": "string"}},
        "content_formats": {"type": "array", "items": {"type": "string"}},
        "tone": {"type": "array", "items": {"type": "string"}},
        "topics": {"type": "array", "items": {"type": "string"}},
        "audience_signals": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
        "account_type": {"type": "string", "enum": ["creator", "brand", "shop", "media", "unknown"]},
        "include_in_portrait": {"type": "boolean"},
        "exclusion_reason": {"type": "string"},
        "language_signals": {"type": "array", "items": {"type": "string"}},
        "geography_signals": {"type": "array", "items": {"type": "string"}},
        "product_role": {"type": "string", "enum": ["wearer", "stylist_reviewer", "adjacent", "non_relevant", "unknown"]},
        "product_role_evidence": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"}, "confidence": {"type": "number"},
    },
    "required": ["visual_style", "palette", "shot_style", "editing_style", "content_formats", "tone", "topics", "audience_signals", "risks", "account_type", "include_in_portrait", "exclusion_reason", "language_signals", "geography_signals", "product_role", "product_role_evidence", "summary", "confidence"],
}

SEED_CURATION_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "excluded": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "properties": {"username": {"type": "string"}, "reason": {"type": "string"}},
                "required": ["username", "reason"],
            },
        },
        "dominant_cluster_summary": {"type": "string"},
    },
    "required": ["excluded", "dominant_cluster_summary"],
}

MATCH_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "nearest_reference": {"type": "string"},
        "shared_signals": {"type": "array", "items": {"type": "string"}},
        "visual_score": {"type": "number"},
        "content_score": {"type": "number"},
        "tone_score": {"type": "number"},
        "audience_score": {"type": "number"},
        "reason": {"type": "string"},
        "risks": {"type": "array", "items": {"type": "string"}},
        "product_fit": {"type": "string", "enum": ["confirmed", "uncertain", "not_fit"]},
        "product_fit_reason": {"type": "string"},
        "personalization_hook": {"type": "string"},
        "evidence_post_urls": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
    },
    "required": ["nearest_reference", "shared_signals", "visual_score", "content_score", "tone_score", "audience_score", "reason", "risks", "product_fit", "product_fit_reason", "personalization_hook", "evidence_post_urls", "confidence"],
}

PORTRAIT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "core_signals": {"type": "array", "items": {"type": "string"}},
        "optional_signals": {"type": "array", "items": {"type": "string"}},
        "anti_signals": {"type": "array", "items": {"type": "string"}},
        "search_terms": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"}, "confidence": {"type": "number"},
    },
    "required": ["core_signals", "optional_signals", "anti_signals", "search_terms", "summary", "confidence"],
}
