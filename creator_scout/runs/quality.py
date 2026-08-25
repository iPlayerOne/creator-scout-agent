"""Deterministic completeness checks shared by run delivery and the dashboard."""

from __future__ import annotations

from typing import Any


def finalist_completeness_issues(finalist: dict[str, Any]) -> list[str]:
    """Return machine-readable reasons why a shortlist item needs repair."""
    issues: list[str] = []
    reference = str(finalist.get("nearest_reference") or "").strip().upper()
    if not reference or reference in {"UNKNOWN", "@UNKNOWN"}:
        issues.append("missing_reference")
    if len(str(finalist.get("why_fits") or "").strip()) < 20:
        issues.append("missing_fit_explanation")
    evidence = finalist.get("evidence_items")
    if not isinstance(evidence, list) or not evidence:
        issues.append("missing_evidence")
    breakdown = finalist.get("score_breakdown")
    if not isinstance(breakdown, dict) or not breakdown.get("component_scores"):
        issues.append("missing_score_breakdown")
    offer = str(finalist.get("offer_draft") or "").strip()
    if len(offer.split()) < 20 or "?" not in offer:
        issues.append("missing_offer")
    return issues


def finalist_completeness(finalist: dict[str, Any]) -> dict[str, Any]:
    issues = finalist_completeness_issues(finalist)
    return {"status": "complete" if not issues else "incomplete", "issues": issues}
