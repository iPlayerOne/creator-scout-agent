"""Deterministic candidate scoring built from bounded component assessments."""

from __future__ import annotations

from typing import Any, Iterable

SCORING_VERSION = "2.1.0"

# The weights reflect the brief: visual and content fit dominate, while tone
# and public audience signals influence the order without overriding product fit.
DEFAULT_WEIGHTS = {
    "visual": 0.35,
    "content": 0.30,
    "tone": 0.15,
    "audience": 0.20,
}

PRODUCT_FIT_CAPS = {
    "confirmed": 100.0,
    "uncertain": 64.0,
    "not_fit": 0.0,
}


def clamp(value: Any, lower: float, upper: float, default: float = 0.0) -> float:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        numeric = default
    return max(lower, min(upper, numeric))


def deterministic_candidate_score(
    component_scores: dict[str, Any],
    *,
    product_fit: str,
    candidate_confidence: Any,
    judge_confidence: Any,
    evidence_count: int,
    available_components: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Calculate final fit and confidence without accepting an LLM total score.

    The LLM may assess bounded components, but this function owns their weights,
    the product-fit gate and the final score. The complete arithmetic is stored
    so an evaluator can reproduce it later.
    """
    availability_was_explicit = available_components is not None
    available = set(available_components or DEFAULT_WEIGHTS)
    available &= DEFAULT_WEIGHTS.keys()
    if not available:
        available = set(DEFAULT_WEIGHTS)
    weight_sum = sum(DEFAULT_WEIGHTS[name] for name in available)
    normalized_weights = {
        name: (DEFAULT_WEIGHTS[name] / weight_sum if name in available else 0.0) for name in DEFAULT_WEIGHTS
    }
    bounded = {name: clamp(component_scores.get(name), 0.0, 100.0) for name in DEFAULT_WEIGHTS}
    contributions = {name: round(bounded[name] * normalized_weights[name], 4) for name in DEFAULT_WEIGHTS}
    pre_gate = round(sum(contributions.values()), 4)
    normalized_product_fit = product_fit if product_fit in PRODUCT_FIT_CAPS else "uncertain"
    product_cap = PRODUCT_FIT_CAPS[normalized_product_fit]
    # Visual and content fit are both required by the campaign brief. A
    # fallback with only one observable component may still be useful for
    # audit, but must not become a finalist after weight normalization.
    core_components_complete = {"visual", "content"}.issubset(available)
    coverage_cap = 100.0 if not availability_was_explicit or core_components_complete else 64.0
    final_score = round(min(pre_gate, product_cap, coverage_cap), 1)

    candidate_conf = clamp(candidate_confidence, 0.0, 1.0, 0.3)
    judge_conf = clamp(judge_confidence, 0.0, 1.0, 0.3)
    evidence_quality = min(1.0, max(0, evidence_count) / 2)
    confidence = round(candidate_conf * 0.4 + judge_conf * 0.4 + evidence_quality * 0.2, 2)

    return {
        "fit_score": final_score,
        "confidence": confidence,
        "scoring_version": SCORING_VERSION,
        "score_breakdown": {
            "component_scores": bounded,
            "weights": {name: round(value, 6) for name, value in normalized_weights.items()},
            "contributions": contributions,
            "available_components": sorted(available),
            "available_weight": round(weight_sum, 4),
            "pre_product_gate": pre_gate,
            "product_fit": normalized_product_fit,
            "product_fit_cap": product_cap,
            "data_coverage_cap": coverage_cap,
            "core_components_complete": core_components_complete,
            "final_score": final_score,
            "confidence_inputs": {
                "candidate_card": candidate_conf,
                "judge": judge_conf,
                "evidence_quality": evidence_quality,
            },
        },
    }


def reproduce_score(breakdown: dict[str, Any]) -> float:
    """Recalculate the saved score; used by the evaluation quality gate."""
    scores = breakdown.get("component_scores", {})
    weights = breakdown.get("weights", {})
    pre_gate = sum(clamp(scores.get(name), 0.0, 100.0) * clamp(weights.get(name), 0.0, 1.0) for name in DEFAULT_WEIGHTS)
    cap = clamp(breakdown.get("product_fit_cap"), 0.0, 100.0, 64.0)
    coverage_cap = clamp(breakdown.get("data_coverage_cap"), 0.0, 100.0, 100.0)
    return round(min(pre_gate, cap, coverage_cap), 1)
