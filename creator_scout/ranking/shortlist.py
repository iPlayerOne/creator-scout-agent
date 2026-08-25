"""Deterministic shortlist policy and ranking."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SelectionPolicy:
    top: int
    min_fit: float
    min_confidence: float
    min_results: int
    no_vision: bool
    allowed_product_roles: frozenset[str]
    allow_fallback_finalists: bool = True
    require_visual_evidence: bool = False
    require_post_evidence: bool = False


def is_finalist(row: dict[str, Any], policy: SelectionPolicy) -> bool:
    """Apply all campaign gates without depending on input order."""
    return (
        row["fit_score"] >= policy.min_fit
        and row["confidence"] >= policy.min_confidence
        and row["nearest_reference"] != "@UNKNOWN"
        and row["product_role"] in policy.allowed_product_roles
        and row["product_fit"] == "confirmed"
        and row.get("eligibility", "eligible") != "rejected"
        and (policy.allow_fallback_finalists or row["match_mode"] == "llm_semantic")
        and (not policy.require_visual_evidence or int(row.get("visual_evidence_count") or 0) > 0)
        and (
            not policy.require_post_evidence
            or any(item.get("kind") == "post" for item in row.get("evidence_items", []))
        )
    )


def rank_finalists(
    rows: list[dict[str, Any]],
    policy: SelectionPolicy,
) -> list[dict[str, Any]]:
    """Return a deterministic top-N shortlist."""
    eligible = [row for row in rows if is_finalist(row, policy)]
    return sorted(
        eligible,
        key=lambda row: (
            -float(row["fit_score"]),
            -float(row["confidence"]),
            str(row.get("platform", "")),
            str(row.get("handle", "")),
        ),
    )[: policy.top]
