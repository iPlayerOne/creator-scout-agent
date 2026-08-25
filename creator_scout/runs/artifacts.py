"""Persistence of a completed run and its reproducibility manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from prompts import PROMPT_VERSION

from ..core.domain import Profile
from ..infrastructure.instagram import canonical_instagram_url
from ..infrastructure.runtime import atomic_write_text, now_iso
from ..ranking.evidence import EVIDENCE_VERSION
from ..ranking.scoring import SCORING_VERSION
from ..ranking.selection import CandidateSelector
from .contracts import FinalistArtifact, QualityGateArtifact, RunManifestArtifact
from .quality import finalist_completeness_issues
from .reporting import build_report, write_csv


def run_quality_gate(
    *,
    mode: str,
    skip_discovery: bool,
    no_vision: bool,
    min_results: int,
    finalist_count: int,
    portrait_analysis_mode: str,
    evaluation_unavailable: int,
    missing_visual_evidence: int,
    incomplete_finalists: int = 0,
) -> dict[str, Any]:
    """Classify a technically completed run without hiding unusable output."""
    shortlist_expected = not skip_discovery
    reasons: list[str] = []
    if evaluation_unavailable:
        reasons.append("semantic_evaluation_unavailable")
    if shortlist_expected and finalist_count < min_results:
        reasons.append("insufficient_finalists")
    if mode == "live" and portrait_analysis_mode != "llm":
        reasons.append("heuristic_reference_analysis")
    if shortlist_expected and mode == "live" and no_vision:
        reasons.append("vision_disabled")
    if shortlist_expected and incomplete_finalists:
        reasons.append("incomplete_finalist_artifacts")
    return QualityGateArtifact.model_validate({
        "status": "degraded" if reasons else "passed",
        "scope": "reference_analysis" if not shortlist_expected else "full_pipeline",
        "reasons": reasons,
        "evaluation_unavailable": evaluation_unavailable,
        "missing_visual_evidence": missing_visual_evidence,
        "incomplete_finalists": incomplete_finalists,
        "fallback_finalists_allowed": mode == "demo",
    }).model_dump(mode="json")


@dataclass(frozen=True)
class RunArtifacts:
    args: argparse.Namespace
    output_dir: Path
    run_id: str
    started_at: str
    started_monotonic: float
    source_label: str
    enabled_platforms: set[str]
    models: dict[str, str]
    valid_handles: list[str]
    issues: list[dict[str, str]]
    all_seed_profiles: list[Profile]
    seed_profiles: list[Profile]
    seed_audit_records: list[dict[str, Any]]
    selector: CandidateSelector
    finalists: list[dict[str, Any]]
    portrait: dict[str, Any]
    provenance: dict[str, dict[str, Any]]
    usage: dict[str, Any]

    def write(self) -> None:
        for finalist in self.finalists:
            FinalistArtifact.model_validate(finalist)
        for identity, record in self.provenance.items():
            record.setdefault("identity", identity)
            record.setdefault("platform", "instagram")

        write_csv(self.output_dir / "cleaned_seed_profiles.csv", [
            {
                "handle": f"@{record['profile']['username']}",
                "profile_url": canonical_instagram_url(record["profile"]["username"]),
                "followers": record["profile"].get("followers") or "UNKNOWN",
                "source": record["profile"].get("source", ""),
                "included_in_portrait": record["included_in_portrait"],
                "decision_reason": record["decision_reason"],
            }
            for record in self.seed_audit_records
        ], [
            "handle", "profile_url", "followers", "source",
            "included_in_portrait", "decision_reason",
        ])
        write_csv(self.output_dir / "excluded.csv", self.issues, ["row", "value", "reason"])
        write_csv(
            self.output_dir / "discovery_raw.csv",
            list(self.provenance.values()),
            [
                "identity", "platform", "handle", "search_query", "search_round",
                "search_rank", "source", "status", "fit_score", "product_fit",
                "product_fit_reason", "product_role", "product_role_evidence",
                "personalization_post_urls", "evidence_items", "scoring_version",
                "score_breakdown", "query_origin", "query_rationale", "rejection_reason",
                "language_eligibility", "geography_eligibility",
            ],
        )
        result_fields = (
            list(self.finalists[0].keys())
            if self.finalists
            else ["profile_url", "handle", "fit_score", "why_fits", "offer_draft"]
        )
        write_csv(self.output_dir / "results.csv", self.finalists, result_fields)
        self._write_json("portrait.json", self.portrait)
        self._write_json("profile_cards.json", self.seed_audit_records)
        self._write_json("candidate_cards.json", self.selector.candidate_card_records)
        self._write_json("usage.json", self.usage)
        report = build_report(
            self.args.mode,
            self.source_label,
            len(self.valid_handles),
            len(self.issues),
            len(self.all_seed_profiles),
            len(self.seed_profiles),
            len(self.selector.candidate_profiles),
            len(self.finalists),
            self.portrait,
        )
        atomic_write_text(self.output_dir / "run_report.md", report)
        self._write_json("run_manifest.json", self._manifest())

    def _write_json(self, name: str, value: Any) -> None:
        atomic_write_text(
            self.output_dir / name,
            json.dumps(value, ensure_ascii=False, indent=2),
        )

    def _manifest(self) -> dict[str, Any]:
        evaluation_unavailable = sum(
            record.get("status") == "evaluation_unavailable"
            for record in self.provenance.values()
        )
        missing_visual_evidence = sum(
            record.get("status") == "rejected"
            and "visual_evidence_unavailable" in str(record.get("rejection_reason", ""))
            for record in self.provenance.values()
        )
        considered = len(self.selector.evaluated)
        scored = len(self.selector.candidate_profiles)
        rejected = sum(
            record.get("status") in {"rejected", "evaluation_unavailable"}
            for record in self.provenance.values()
        )
        incomplete_finalists = sum(bool(finalist_completeness_issues(item)) for item in self.finalists)
        manifest: dict[str, Any] = {
            "schema_version": "1.0.0",
            "run_id": self.run_id,
            "mode": self.args.mode,
            "started_at": self.started_at,
            "finished_at": now_iso(),
            "duration_seconds": round(time.monotonic() - self.started_monotonic, 3),
            "source": self.source_label,
            "enabled_platforms": sorted(self.enabled_platforms),
            "models": self.models,
            "prompt_version": PROMPT_VERSION,
            "scoring_version": SCORING_VERSION,
            "evidence_version": EVIDENCE_VERSION,
            "thresholds": {
                "min_fit": self.selector.policy.min_fit,
                "min_confidence": self.selector.policy.min_confidence,
                "min_results": self.args.min_results,
                "top": self.args.top,
                "benchmark_pool_size": max(
                    0, int(getattr(self.args, "benchmark_pool_size", 0) or 0)
                ),
            },
            "counts": {
                "input_handles": len(self.valid_handles),
                "seed_profiles_analyzed": len(self.all_seed_profiles),
                "seed_profiles_in_portrait": len(self.seed_profiles),
                "candidates_considered": considered,
                "candidates_scored": scored,
                # Kept for consumers of schema 1.0.0; unlike the old value,
                # this now includes deterministic and semantic rejections.
                "candidates_evaluated": considered,
                "candidates_rejected": rejected,
                "finalists": len(self.finalists),
                "issues": len(self.issues),
            },
            "human_approval_required": True,
            "quality_gate": run_quality_gate(
                mode=self.args.mode,
                skip_discovery=bool(getattr(self.args, "skip_discovery", False)),
                no_vision=bool(self.args.no_vision),
                min_results=int(self.args.min_results),
                finalist_count=len(self.finalists),
                portrait_analysis_mode=str(self.portrait.get("analysis_mode") or ""),
                evaluation_unavailable=evaluation_unavailable,
                missing_visual_evidence=missing_visual_evidence,
                incomplete_finalists=incomplete_finalists,
            ),
            "usage": self.usage,
        }
        artifact_names = (
            "cleaned_seed_profiles.csv", "excluded.csv", "discovery_raw.csv",
            "results.csv", "portrait.json", "profile_cards.json",
            "candidate_cards.json", "run_report.md",
            "usage.json",
        )
        manifest["artifacts_sha256"] = {
            name: hashlib.sha256((self.output_dir / name).read_bytes()).hexdigest()
            for name in artifact_names
            if (self.output_dir / name).is_file()
        }
        return RunManifestArtifact.model_validate(manifest).model_dump(mode="json")
