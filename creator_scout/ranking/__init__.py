"""Evidence-backed matching, scoring and shortlist selection."""

from .scoring import SCORING_VERSION, deterministic_candidate_score, reproduce_score

__all__ = ["SCORING_VERSION", "deterministic_candidate_score", "reproduce_score"]
