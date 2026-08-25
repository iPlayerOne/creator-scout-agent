"""Autonomous Instagram discovery strategy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.config import ScoutSettings
from ..core.domain import Profile, profile_identity
from ..infrastructure.cache import Cache
from ..infrastructure.instagram import contextualize_search_query, valid_instagram_handle
from ..infrastructure.usage import UsageLedger
from ..ports.contracts import ProfileProviderPort
from ..ports.progress import ProgressReporter, RunStage
from ..ranking.selection import CandidateSelector
from .factories import DiscoveryFactories
from .policy import cached_candidate_priority, needs_more_candidates, product_search_queries


@dataclass
class InstagramDiscovery:
    args: Any
    settings: ScoutSettings
    selector: CandidateSelector
    cache: Cache
    issues: list[dict[str, str]]
    progress: ProgressReporter
    provider: ProfileProviderPort
    portrait: dict[str, Any]
    target_languages: str
    target_geography: str
    allowed_product_roles: set[str]
    token: str
    seed_profiles: list[Profile]
    factories: DiscoveryFactories
    stop_after_shortlist: bool
    usage: UsageLedger | None = None

    def run(self) -> None:
        search_provider = self.factories.instagram_search(self.token)
        attach_usage = getattr(search_provider, "attach_usage", None)
        if self.usage is not None and callable(attach_usage):
            attach_usage(self.usage)
        round_budget = max(
            1,
            (self.args.candidate_limit + self.args.search_rounds) // (self.args.search_rounds + 1),
        )
        self._evaluate_prior_discoveries()
        self._evaluate_related_profiles(round_budget)
        self._search_rounds(search_provider, round_budget)

    def _evaluate_prior_discoveries(self) -> None:
        if not self.settings.reuse_discovered_candidates:
            return
        cached = [
            profile
            for profile in self.cache.all_candidate_profiles()
            if profile.platform == "instagram"
            and profile.username not in self.selector.input_usernames
            and (self.args.no_vision or self.cache.has_visual(profile))
        ]
        cached.sort(
            key=lambda profile: cached_candidate_priority(
                profile,
                self.cache,
                self.allowed_product_roles,
            ),
            reverse=True,
        )
        selected = [
            profile
            for profile in cached
            if cached_candidate_priority(
                profile,
                self.cache,
                self.allowed_product_roles,
            )[:2]
            == (1, 1)
        ][: self.args.candidate_limit]
        for rank, profile in enumerate(selected, start=1):
            identity = profile_identity(profile)
            self.selector.provenance[identity] = {
                "handle": profile.username,
                "platform": profile.platform,
                "identity": identity,
                "search_query": "saved_discovery_cache",
                "query_origin": "local_cache",
                "query_rationale": "Ранее найден автоматически; повторно оценён без расхода Apify",
                "search_round": 0,
                "search_rank": rank,
                "source": "local_cache",
            }
        if selected:
            self.progress.emit(
                RunStage.DISCOVERY,
                f"проверяю {len(selected)} ранее найденных профилей без Apify",
                total=len(selected),
                provider="cache",
            )
            self.selector.evaluate(selected, stop_when_satisfied=False)

    def _evaluate_related_profiles(self, round_budget: int) -> None:
        related_to: dict[str, list[str]] = {}
        for reference in self.seed_profiles:
            for handle in reference.related_handles:
                if handle not in self.selector.input_usernames and valid_instagram_handle(handle):
                    related_to.setdefault(handle, []).append(reference.username)
        ranked = sorted(related_to, key=lambda handle: (-len(related_to[handle]), handle))
        selected = ranked[:round_budget] if needs_more_candidates(self.selector, self.args) else []
        for rank, handle in enumerate(selected, start=1):
            self.selector.provenance[handle] = {
                "handle": handle,
                "search_query": "related_to:" + ",".join(f"@{name}" for name in related_to[handle][:3]),
                "query_origin": "related_profiles",
                "query_rationale": "Instagram показывает профиль как связанный с несколькими подходящими референсами",
                "search_round": 0,
                "search_rank": rank,
                "source": "apify/profile-relatedProfiles",
            }
        if not selected:
            return
        self.progress.emit(
            RunStage.DISCOVERY,
            f"проверяю {len(selected)} профилей из relatedProfiles",
            total=len(selected),
            provider="Apify",
        )
        profiles = self._profiles(selected)
        self.selector.evaluate(
            profiles,
            stop_when_satisfied=self.stop_after_shortlist,
        )

    def _query_pool(self) -> tuple[list[str], list[str]]:
        raw_terms = [str(term).strip() for term in self.portrait.get("search_terms", []) if str(term).strip()]
        fallback_terms = [
            str(term).strip()
            for term in (self.portrait.get("core_signals", []) + self.portrait.get("optional_signals", []))
            if str(term).strip()
        ]
        product_queries = product_search_queries(
            self.settings.product_search_topic,
            self.target_languages,
        )
        return list(dict.fromkeys(product_queries + raw_terms + fallback_terms)), product_queries

    def _search_rounds(self, search_provider: Any, round_budget: int) -> None:
        query_pool, product_queries = self._query_pool()
        if not query_pool:
            raise RuntimeError("Портрет не сформировал поисковые запросы")
        for round_number in range(1, self.args.search_rounds + 1):
            if (
                not needs_more_candidates(self.selector, self.args)
                or len(self.selector.evaluated) >= self.args.candidate_limit
            ):
                break
            start = (round_number - 1) * self.args.queries_per_round
            base_terms = query_pool[start : start + self.args.queries_per_round]
            if not base_terms:
                base_terms = [f"{term} blogger" for term in query_pool[:3]]
            search_type = "popular" if all(term in product_queries for term in base_terms) else "user"
            contextual_terms = (
                base_terms
                if search_type == "popular"
                else [
                    contextualize_search_query(
                        term,
                        self.target_languages,
                        self.target_geography,
                    )
                    for term in base_terms
                ]
            )
            query_metadata = {
                actual: {
                    "query_origin": "product_constraint" if term in product_queries else "portrait",
                    "query_rationale": (
                        f"Проверяет прямую совместимость с продуктом: {self.settings.product_search_topic}"
                        if term in product_queries
                        else "Сформирован из повторяющихся признаков очищенной референсной базы"
                    ),
                }
                for term, actual in zip(base_terms, contextual_terms)
            }
            self.progress.emit(
                RunStage.DISCOVERY,
                f"поиск, раунд {round_number}: {', '.join(contextual_terms)}",
                provider="Apify",
                metadata={"round": round_number, "queries": contextual_terms},
            )
            discoveries, search_issues = search_provider.users(
                contextual_terms[: self.args.queries_per_round],
                self.args.search_limit * round_number,
                round_number,
                search_type=search_type,
            )
            self.issues.extend(search_issues)
            handles = self._new_handles(discoveries, query_metadata, round_budget)
            if not handles:
                continue
            profiles = self._profiles(handles)
            received = {profile.username for profile in profiles}
            for handle in handles:
                if handle not in received:
                    self.selector.provenance[handle].update(
                        {
                            "status": "rejected",
                            "rejection_reason": "profile_not_returned",
                        }
                    )
            self.selector.evaluate(
                profiles,
                stop_when_satisfied=self.stop_after_shortlist,
            )

    def _new_handles(
        self,
        discoveries: list[dict[str, Any]],
        query_metadata: dict[str, dict[str, str]],
        round_budget: int,
    ) -> list[str]:
        handles: list[str] = []
        for item in sorted(
            discoveries,
            key=lambda row: int(row.get("search_rank", 999999)),
        ):
            handle = str(item["handle"])
            if (
                handle in self.selector.input_usernames
                or handle in self.selector.evaluated
                or handle in self.selector.provenance
            ):
                continue
            item.update(query_metadata.get(str(item.get("search_query")), {}))
            self.selector.provenance[handle] = item
            handles.append(handle)
            if len(handles) >= round_budget or len(self.selector.evaluated) + len(handles) >= self.args.candidate_limit:
                break
        return handles

    def _profiles(self, handles: list[str]) -> list[Profile]:
        cached = [
            profile
            for profile in self.cache.candidate_profiles(handles)
            if self.args.no_vision or self.cache.has_visual(profile)
        ]
        cached_names = {profile.username for profile in cached}
        fetched, fetch_issues = self.provider.profiles([handle for handle in handles if handle not in cached_names])
        self.issues.extend(fetch_issues)
        self.cache.add_candidate_profiles(fetched)
        return cached + fetched
