"""Versioned contracts for artifacts crossing a completed-run boundary."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class ArtifactModel(BaseModel):
    """Accept additive fields while keeping critical fields type-safe."""

    model_config = ConfigDict(extra="allow")


class FinalistArtifact(ArtifactModel):
    profile_url: HttpUrl
    handle: str = Field(min_length=1)
    platform: Literal["instagram", "youtube", "telegram"]
    fit_score: float = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=1)
    nearest_reference: str = Field(min_length=1)
    why_fits: str = Field(min_length=1)
    evidence_items: list[dict[str, Any]] = Field(default_factory=list)
    product_fit: Literal["confirmed", "uncertain", "not_fit"]
    match_mode: str = Field(min_length=1)
    offer_draft: str
    status: str = Field(min_length=1)


class QualityGateArtifact(ArtifactModel):
    status: Literal["passed", "degraded"]
    scope: Literal["reference_analysis", "full_pipeline"]
    reasons: list[str]
    evaluation_unavailable: int = Field(ge=0)
    missing_visual_evidence: int = Field(ge=0)
    incomplete_finalists: int = Field(default=0, ge=0)
    fallback_finalists_allowed: bool


class RunCountsArtifact(ArtifactModel):
    input_handles: int = Field(ge=0)
    seed_profiles_analyzed: int = Field(ge=0)
    seed_profiles_in_portrait: int = Field(ge=0)
    candidates_considered: int = Field(ge=0)
    candidates_scored: int = Field(ge=0)
    candidates_evaluated: int = Field(ge=0)
    candidates_rejected: int = Field(ge=0)
    finalists: int = Field(ge=0)
    issues: int = Field(ge=0)


class RunManifestArtifact(ArtifactModel):
    schema_version: Literal["1.0.0"]
    run_id: str = Field(min_length=1)
    mode: Literal["demo", "live"]
    started_at: str = Field(min_length=1)
    finished_at: str = Field(min_length=1)
    duration_seconds: float = Field(ge=0)
    source: str = Field(min_length=1)
    enabled_platforms: list[Literal["instagram", "youtube", "telegram"]]
    models: dict[str, str]
    prompt_version: str = Field(min_length=1)
    scoring_version: str = Field(min_length=1)
    evidence_version: str = Field(min_length=1)
    thresholds: dict[str, Any]
    counts: RunCountsArtifact
    human_approval_required: bool
    quality_gate: QualityGateArtifact
    usage: dict[str, Any]
    artifacts_sha256: dict[str, str]
