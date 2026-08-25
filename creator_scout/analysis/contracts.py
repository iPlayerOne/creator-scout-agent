"""Typed semantic contracts owned by the analysis capability."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ProfileCard(BaseModel):
    """Validated meaning extracted from one public creator profile."""

    model_config = ConfigDict(extra="allow")

    visual_style: list[str]
    palette: list[str]
    shot_style: list[str]
    editing_style: list[str]
    content_formats: list[str]
    tone: list[str]
    topics: list[str]
    audience_signals: list[str]
    risks: list[str]
    account_type: Literal["creator", "brand", "shop", "media", "unknown"]
    include_in_portrait: bool
    exclusion_reason: str
    language_signals: list[str]
    geography_signals: list[str]
    product_role: Literal["wearer", "stylist_reviewer", "adjacent", "non_relevant", "unknown"]
    product_role_evidence: list[str]
    summary: str
    confidence: float = Field(ge=0, le=1)


class CreatorPortrait(BaseModel):
    """Searchable aggregate derived from the curated reference base."""

    model_config = ConfigDict(extra="allow")

    core_signals: list[str]
    optional_signals: list[str]
    anti_signals: list[str]
    search_terms: list[str]
    summary: str
    confidence: float = Field(ge=0, le=1)
    analysis_mode: Literal["llm", "heuristic_fallback"]
