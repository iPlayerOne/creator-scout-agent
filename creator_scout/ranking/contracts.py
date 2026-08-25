"""Typed result produced by candidate matching."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CandidateMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fit_score: float = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=1)
    scoring_version: str = Field(min_length=1)
    score_breakdown: dict[str, Any]
    nearest_reference: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    engagement_rate_median: float | Literal["UNKNOWN"]
    evidence: list[str]
    risks: list[str]
    product_fit: Literal["confirmed", "uncertain", "not_fit"]
    product_fit_reason: str
    personalization_hook: str
    evidence_post_urls: list[str]
    evidence_items: list[dict[str, Any]]
    match_mode: Literal["llm_semantic", "structured_fallback"]
