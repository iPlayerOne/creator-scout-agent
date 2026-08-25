"""Candidate evaluation and shortlist state, independent from discovery providers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any

from ..core.domain import Profile, display_profile_handle, profile_cache_key, profile_identity
from ..infrastructure.cache import Cache
from ..ports.progress import ProgressReporter, RunStage
from .eligibility import campaign_eligibility
from .evaluation import CandidateEvaluation, CandidateEvaluator
from .shortlist import SelectionPolicy, rank_finalists

if TYPE_CHECKING:
    from ..analysis.service import ProfileAnalyzer
    from .matching import CandidateMatcher


@dataclass
class CandidateSelector:
    """Score candidate profiles and own the mutable shortlist state."""

    profile_analyzer: "ProfileAnalyzer"
    matcher: "CandidateMatcher"
    target_languages: str
    target_geography: str
    cache: Cache
    seed_profiles: list[Profile]
    seed_cards: list[dict[str, Any]]
    input_usernames: set[str]
    provenance: dict[str, dict[str, Any]]
    policy: SelectionPolicy
    workers: int = 1
    progress: ProgressReporter = field(default_factory=ProgressReporter)
    candidate_rows: list[dict[str, Any]] = field(default_factory=list)
    candidate_card_records: list[dict[str, Any]] = field(default_factory=list)
    candidate_profiles: list[Profile] = field(default_factory=list)
    evaluated: set[str] = field(default_factory=set)
    evaluation_failures: list[dict[str, str]] = field(default_factory=list)

    def finalists(self) -> list[dict[str, Any]]:
        return rank_finalists(self.candidate_rows, self.policy)

    def _evaluator(self) -> CandidateEvaluator:
        return CandidateEvaluator(
            profile_analyzer=self.profile_analyzer,
            matcher=self.matcher,
            cache=self.cache,
            seed_profiles=self.seed_profiles,
            seed_cards=self.seed_cards,
            target_languages=self.target_languages,
            target_geography=self.target_geography,
            policy=self.policy,
        )

    def evaluate(self, profiles: list[Profile], *, stop_when_satisfied: bool = True) -> None:
        pending = iter(profiles)
        while True:
            if stop_when_satisfied and len(self.finalists()) >= self.policy.min_results:
                break
            batch: list[Profile] = []
            while len(batch) < max(1, self.workers):
                try:
                    candidate = next(pending)
                except StopIteration:
                    break
                identity = profile_identity(candidate)
                if identity in self.evaluated or (
                    candidate.platform == "instagram" and candidate.username in self.input_usernames
                ):
                    continue
                self.evaluated.add(identity)
                record = self.provenance.setdefault(identity, {})
                if candidate.is_private:
                    record.update({"status": "rejected", "rejection_reason": "private_profile"})
                    continue
                self.progress.emit(
                    RunStage.MATCHING,
                    f"оцениваю {candidate.platform}: {display_profile_handle(candidate)}",
                    processed=len(self.evaluated),
                )
                batch.append(candidate)
            if not batch:
                break
            evaluator = self._evaluator()
            with ThreadPoolExecutor(
                max_workers=min(max(1, self.workers), len(batch)),
                thread_name_prefix="candidate-analysis",
            ) as executor:
                evaluations = list(executor.map(evaluator.evaluate, batch))
            for evaluation in evaluations:
                self._record_evaluation(evaluation)

    def _record_evaluation(self, evaluation: CandidateEvaluation) -> None:
        candidate = evaluation.profile
        card = evaluation.card
        score = evaluation.score
        identity = profile_identity(candidate)
        record = self.provenance.setdefault(identity, {})
        self.candidate_card_records.append(
            {
                "profile": asdict(candidate),
                "card": card,
                "discovery": record,
            }
        )
        product_role = str(card.get("product_role", "unknown"))
        record.update(
            {
                "product_role": product_role,
                "product_role_evidence": card.get("product_role_evidence", []),
            }
        )
        eligibility = campaign_eligibility(
            candidate,
            card,
            target_languages=self.target_languages,
            target_geography=self.target_geography,
        )
        record.update(
            {
                "language_eligibility": eligibility.language,
                "geography_eligibility": eligibility.geography,
            }
        )
        if score is None:
            status = "evaluation_failed" if evaluation.technical_failure else "rejected"
            record.update({"status": status, "rejection_reason": evaluation.rejection_reason})
            if evaluation.technical_failure:
                self.evaluation_failures.append(
                    {
                        "identity": identity,
                        "handle": display_profile_handle(candidate),
                        "reason": evaluation.rejection_reason,
                    }
                )
            return
        self.candidate_profiles.append(candidate)
        record.update(
            {
                "status": "scored",
                "fit_score": score["fit_score"],
                "product_fit": score["product_fit"],
                "product_fit_reason": score["product_fit_reason"],
                "personalization_post_urls": score["evidence_post_urls"],
                "evidence_items": score["evidence_items"],
                "scoring_version": score["scoring_version"],
                "score_breakdown": score["score_breakdown"],
            }
        )
        if score["product_fit"] != "confirmed":
            record.update(
                {
                    "status": "rejected",
                    "rejection_reason": f"product_fit={score['product_fit']}: {score['product_fit_reason']}",
                }
            )
        elif score.get("match_mode") != "llm_semantic" and not self.policy.allow_fallback_finalists:
            record.update(
                {
                    "status": "evaluation_unavailable",
                    "rejection_reason": "semantic_judge_unavailable: кандидат сохранён для аудита, но не допущен в shortlist",
                }
            )
        self.candidate_rows.append(
            {
                "profile_url": candidate.url,
                "handle": display_profile_handle(candidate),
                "platform": candidate.platform,
                "external_id": candidate.external_id,
                "image_key": profile_cache_key(candidate),
                "full_name": candidate.full_name or "UNKNOWN",
                "followers": candidate.followers if candidate.followers is not None else "UNKNOWN",
                "fit_score": score["fit_score"],
                "confidence": score["confidence"],
                "nearest_reference": score["nearest_reference"],
                "why_fits": score["reason"],
                "evidence": score["evidence"],
                "evidence_items": score["evidence_items"],
                "scoring_version": score["scoring_version"],
                "score_breakdown": score["score_breakdown"],
                "median_engagement_pct": score["engagement_rate_median"],
                "risks_and_checks": score["risks"],
                "product_fit": score["product_fit"],
                "product_fit_reason": score["product_fit_reason"],
                "product_role": product_role,
                "product_role_evidence": card.get("product_role_evidence", []),
                "visual_evidence_count": int(card.get("visual_evidence_count") or 0),
                "eligibility": "eligible" if eligibility.eligible else "rejected",
                "language_eligibility": eligibility.language,
                "geography_eligibility": eligibility.geography,
                "personalization_hook": score["personalization_hook"],
                "personalization_post_urls": score["evidence_post_urls"],
                "search_query": record.get("search_query", "manual/demo"),
                "search_round": record.get("search_round", 0),
                "match_mode": score.get("match_mode", "UNKNOWN"),
                "offer_draft": "",
                "status": "К ручной проверке",
                "data_source": candidate.source,
            }
        )
