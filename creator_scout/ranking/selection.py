"""Candidate evaluation and shortlist state, independent from discovery providers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from ..analysis.service import Analyzer
from ..core.domain import Profile, display_profile_handle, profile_cache_key, profile_identity
from ..infrastructure.cache import Cache


@dataclass(frozen=True)
class SelectionPolicy:
    top: int
    min_fit: float
    min_confidence: float
    min_results: int
    no_vision: bool
    allowed_product_roles: frozenset[str]


@dataclass(frozen=True)
class CandidateEvaluation:
    profile: Profile
    card: dict[str, Any]
    score: dict[str, Any] | None
    rejection_reason: str = ""


@dataclass
class CandidateSelector:
    """Score candidate profiles and own the mutable shortlist state."""

    analyzer: Analyzer
    cache: Cache
    seed_profiles: list[Profile]
    seed_cards: list[dict[str, Any]]
    input_usernames: set[str]
    provenance: dict[str, dict[str, Any]]
    policy: SelectionPolicy
    workers: int = 1
    progress: Callable[[str], None] = lambda _message: None
    candidate_rows: list[dict[str, Any]] = field(default_factory=list)
    candidate_card_records: list[dict[str, Any]] = field(default_factory=list)
    candidate_profiles: list[Profile] = field(default_factory=list)
    evaluated: set[str] = field(default_factory=set)

    def finalists(self) -> list[dict[str, Any]]:
        ranked = sorted(self.candidate_rows, key=lambda row: row["fit_score"], reverse=True)
        return [
            row
            for row in ranked
            if row["fit_score"] >= self.policy.min_fit
            and row["confidence"] >= self.policy.min_confidence
            and row["nearest_reference"] != "@UNKNOWN"
            and row["product_role"] in self.policy.allowed_product_roles
            and row["product_fit"] == "confirmed"
        ][: self.policy.top]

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
                self.progress(f"оцениваю {candidate.platform}: {display_profile_handle(candidate)}")
                batch.append(candidate)
            if not batch:
                break
            with ThreadPoolExecutor(
                max_workers=min(max(1, self.workers), len(batch)),
                thread_name_prefix="candidate-analysis",
            ) as executor:
                evaluations = list(executor.map(self._evaluate_candidate, batch))
            for evaluation in evaluations:
                self._record_evaluation(evaluation)

    def _evaluate_candidate(self, candidate: Profile) -> CandidateEvaluation:
        card = self.analyzer.profile_card(candidate, self.cache, vision=False)
        if card.get("account_type") != "creator" or not card.get("include_in_portrait", False):
            reason = card.get("exclusion_reason") or f"account_type={card.get('account_type')}"
            return CandidateEvaluation(candidate, card, None, str(reason))
        if not self.policy.no_vision:
            card = self.analyzer.profile_card(
                candidate,
                self.cache,
                vision=True,
                product_role_vision=True,
            )
        product_role = str(card.get("product_role", "unknown"))
        if product_role not in self.policy.allowed_product_roles:
            reason = f"product_role={product_role}: автор не показывает продукт в разрешённой роли"
            return CandidateEvaluation(candidate, card, None, reason)
        score = self.analyzer.semantic_match(
            candidate,
            card,
            self.seed_profiles,
            self.seed_cards,
        )
        return CandidateEvaluation(candidate, card, score)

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
        if score is None:
            record.update({"status": "rejected", "rejection_reason": evaluation.rejection_reason})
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
