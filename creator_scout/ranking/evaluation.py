"""Evaluation of one candidate, independent from batching and shortlist state."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..core.domain import Profile
from ..infrastructure.cache import Cache
from .eligibility import campaign_eligibility
from .shortlist import SelectionPolicy

if TYPE_CHECKING:
    from ..analysis.service import ProfileAnalyzer
    from .matching import CandidateMatcher


@dataclass(frozen=True)
class CandidateEvaluation:
    profile: Profile
    card: dict[str, Any]
    score: dict[str, Any] | None
    rejection_reason: str = ""
    technical_failure: bool = False


@dataclass(frozen=True)
class CandidateEvaluator:
    profile_analyzer: "ProfileAnalyzer"
    matcher: "CandidateMatcher"
    cache: Cache
    seed_profiles: list[Profile]
    seed_cards: list[dict[str, Any]]
    target_languages: str
    target_geography: str
    policy: SelectionPolicy

    def evaluate(self, candidate: Profile) -> CandidateEvaluation:
        """Evaluate one profile while containing profile-specific failures."""
        try:
            return self._evaluate(candidate)
        except Exception as error:  # one malformed profile must not abort the batch
            error_type = type(error).__name__
            return CandidateEvaluation(
                candidate,
                {
                    "account_type": "unknown",
                    "include_in_portrait": False,
                    "product_role": "unknown",
                    "product_role_evidence": [],
                    "analysis_mode": "evaluation_error",
                    "language_signals": [],
                    "geography_signals": [],
                },
                None,
                f"evaluation_error:{error_type}",
                technical_failure=True,
            )

    def _evaluate(self, candidate: Profile) -> CandidateEvaluation:
        prefilter = campaign_eligibility(
            candidate,
            {},
            target_languages=self.target_languages,
            target_geography=self.target_geography,
        )
        if not prefilter.eligible:
            return CandidateEvaluation(
                candidate,
                {
                    "account_type": "unknown",
                    "include_in_portrait": False,
                    "product_role": "unknown",
                    "product_role_evidence": [],
                    "analysis_mode": "deterministic_prefilter",
                    "language_signals": [prefilter.language],
                    "geography_signals": [prefilter.geography],
                },
                None,
                f"campaign_mismatch: {prefilter.reason}",
            )

        use_vision = not self.policy.no_vision
        card = self.profile_analyzer.profile_card(
            candidate,
            self.cache,
            vision=use_vision,
            product_role_vision=use_vision,
        )
        if card.get("account_type") != "creator" or not card.get("include_in_portrait", False):
            reason = card.get("exclusion_reason") or (f"account_type={card.get('account_type')}")
            return CandidateEvaluation(candidate, card, None, str(reason))

        eligibility = campaign_eligibility(
            candidate,
            card,
            target_languages=self.target_languages,
            target_geography=self.target_geography,
        )
        if not eligibility.eligible:
            return CandidateEvaluation(
                candidate,
                card,
                None,
                f"campaign_mismatch: {eligibility.reason}",
            )
        if self.policy.require_visual_evidence and int(card.get("visual_evidence_count") or 0) <= 0:
            return CandidateEvaluation(
                candidate,
                card,
                None,
                "visual_evidence_unavailable: визуальное соответствие нельзя проверить",
            )

        product_role = str(card.get("product_role", "unknown"))
        if product_role not in self.policy.allowed_product_roles:
            return CandidateEvaluation(
                candidate,
                card,
                None,
                f"product_role={product_role}: автор не показывает продукт в разрешённой роли",
            )

        score = self.matcher.semantic_match(
            candidate,
            card,
            self.seed_profiles,
            self.seed_cards,
        )
        return CandidateEvaluation(candidate, card, score)
