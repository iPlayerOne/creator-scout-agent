"""Grounded, auditable evidence records for candidate decisions."""

from __future__ import annotations

import hashlib
from typing import Any, Iterable

from ..core.domain import Profile, post_text
from ..infrastructure.runtime import now_iso

EVIDENCE_VERSION = "1.0.0"


def evidence_source_hash(source_url: str, source_excerpt: str, published_at: str) -> str:
    """Fingerprint the exact provider fragment used as evidence."""
    payload = f"{source_url}\n{source_excerpt}\n{published_at}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _clean_facts(values: Iterable[Any]) -> list[str]:
    facts = []
    for value in values:
        fact = str(value).strip()
        if not fact or "unknown" in fact.casefold() or fact in facts:
            continue
        facts.append(fact[:320])
    return facts


def build_evidence_items(
    profile: Profile,
    *,
    facts: Iterable[Any],
    post_urls: Iterable[str],
    confidence: Any,
    personalization_hook: str = "",
    observed_at: str | None = None,
) -> list[dict[str, Any]]:
    """Attach every model observation to a real profile or post URL.

    Source excerpts always come from provider data. Model-written observations
    remain explicitly labelled as such and never replace the underlying text.
    """
    observed = observed_at or now_iso()
    clean_facts = _clean_facts(facts)
    if personalization_hook and "unknown" not in personalization_hook.casefold():
        hook = personalization_hook.strip()[:320]
        if hook and hook not in clean_facts:
            clean_facts.insert(0, hook)
    try:
        bounded_confidence = max(0.0, min(1.0, float(confidence)))
    except (TypeError, ValueError):
        bounded_confidence = 0.3

    post_by_url = {str(post.get("url")): post for post in profile.latest_posts[:8] if str(post.get("url") or "")}
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for index, url in enumerate(post_urls):
        url = str(url).strip()
        if not url or url in seen_urls or url not in post_by_url:
            continue
        seen_urls.add(url)
        post = post_by_url[url]
        excerpt = post_text(post).strip()[:240]
        fact = clean_facts[min(index, len(clean_facts) - 1)] if clean_facts else excerpt
        if not fact:
            continue
        items.append(
            _evidence_record(
                profile=profile,
                kind="post",
                fact=fact,
                source_url=url,
                source_excerpt=excerpt,
                observed_at=observed,
                published_at=str(post.get("timestamp") or post.get("takenAt") or post.get("date") or ""),
                confidence=bounded_confidence,
            )
        )

    # Preserve at least one inspectable source even when the provider has no
    # post permalink. This is profile-level evidence, not proof of a post fact.
    if not items:
        fact = (
            clean_facts[0]
            if clean_facts
            else (profile.bio.strip()[:320] or "Публичная карточка профиля доступна для ручной проверки")
        )
        items.append(
            _evidence_record(
                profile=profile,
                kind="profile",
                fact=fact,
                source_url=profile.url,
                source_excerpt=profile.bio.strip()[:240],
                observed_at=observed,
                published_at="",
                confidence=bounded_confidence,
            )
        )
    return items[:3]


def _evidence_record(
    *,
    profile: Profile,
    kind: str,
    fact: str,
    source_url: str,
    source_excerpt: str,
    observed_at: str,
    published_at: str,
    confidence: float,
) -> dict[str, Any]:
    identity = f"{profile.platform}|{source_url}|{fact}"
    return {
        "evidence_id": hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16],
        "schema_version": EVIDENCE_VERSION,
        "kind": kind,
        "fact": fact,
        "source_url": source_url,
        "source_excerpt": source_excerpt,
        "source_sha256": evidence_source_hash(source_url, source_excerpt, published_at),
        "observed_at": observed_at,
        "published_at": published_at,
        "confidence": round(confidence, 2),
        "platform": profile.platform,
        "profile_identity": profile.username or profile.external_id,
        "origin": "model_observation_over_provider_data",
    }
