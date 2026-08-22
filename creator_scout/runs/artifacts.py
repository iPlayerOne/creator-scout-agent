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
from ..infrastructure.runtime import now_iso
from ..ranking.evidence import EVIDENCE_VERSION
from ..ranking.scoring import SCORING_VERSION
from ..ranking.selection import CandidateSelector
from .reporting import build_report, write_csv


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

    def write(self) -> None:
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
        (self.output_dir / "run_report.md").write_text(report, encoding="utf-8")
        self._write_json("run_manifest.json", self._manifest())

    def _write_json(self, name: str, value: Any) -> None:
        (self.output_dir / name).write_text(
            json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _manifest(self) -> dict[str, Any]:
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
                "min_fit": self.args.min_fit,
                "min_confidence": self.args.min_confidence,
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
                "candidates_evaluated": len(self.selector.candidate_profiles),
                "finalists": len(self.finalists),
                "issues": len(self.issues),
            },
            "human_approval_required": True,
        }
        artifact_names = (
            "cleaned_seed_profiles.csv", "excluded.csv", "discovery_raw.csv",
            "results.csv", "portrait.json", "profile_cards.json",
            "candidate_cards.json", "run_report.md",
        )
        manifest["artifacts_sha256"] = {
            name: hashlib.sha256((self.output_dir / name).read_bytes()).hexdigest()
            for name in artifact_names
            if (self.output_dir / name).is_file()
        }
        return manifest
