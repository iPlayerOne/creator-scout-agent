"""Offline quality gate for a completed creator-scout run."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..core.domain import post_text
from ..infrastructure.runtime import now_iso
from ..ranking.evidence import evidence_source_hash
from ..ranking.scoring import SCORING_VERSION, reproduce_score

EVALUATION_VERSION = "1.0.0"


@dataclass
class Check:
    name: str
    passed: bool
    detail: str
    critical: bool = False


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _jsonish(value: Any, default: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def _number(value: Any, default: float = -1.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _iso_datetime(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def _add(checks: dict[str, list[Check]], dimension: str, name: str, passed: bool, detail: str, *, critical: bool = False) -> None:
    checks.setdefault(dimension, []).append(Check(name, bool(passed), detail, critical))


def evaluate_run(output_dir: Path, *, min_candidates: int = 3, max_candidates: int = 5) -> dict[str, Any]:
    output_dir = output_dir.resolve()
    results = _read_csv(output_dir / "results.csv")
    seeds = _read_csv(output_dir / "cleaned_seed_profiles.csv")
    discovery = _read_csv(output_dir / "discovery_raw.csv")
    cards_path = output_dir / "candidate_cards.json"
    try:
        candidate_cards = json.loads(cards_path.read_text(encoding="utf-8")) if cards_path.exists() else []
    except json.JSONDecodeError:
        candidate_cards = []
    manifest_path = output_dir / "run_manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    except json.JSONDecodeError:
        manifest = {}
    checks: dict[str, list[Check]] = {}

    seed_urls = {row.get("profile_url", "").rstrip("/") for row in seeds if row.get("profile_url")}
    result_urls = [row.get("profile_url", "").rstrip("/") for row in results]
    _add(checks, "ingestion", "seed_profiles_present", bool(seeds), f"seed profiles: {len(seeds)}", critical=True)
    _add(checks, "ingestion", "seed_profiles_unique", len(seed_urls) == len(seeds), f"unique: {len(seed_urls)} / {len(seeds)}")
    _add(checks, "ingestion", "portrait_present", (output_dir / "portrait.json").exists(), "portrait.json exists", critical=True)

    count_ok = min_candidates <= len(results) <= max_candidates
    _add(checks, "candidates", "candidate_count", count_ok, f"expected {min_candidates}-{max_candidates}, got {len(results)}", critical=True)
    _add(checks, "candidates", "candidate_urls_unique", len(set(result_urls)) == len(result_urls), f"unique: {len(set(result_urls))} / {len(result_urls)}", critical=True)
    _add(checks, "candidates", "no_seed_duplicates", not (set(result_urls) & seed_urls), f"overlap: {sorted(set(result_urls) & seed_urls)}", critical=True)
    _add(checks, "candidates", "discovery_audit_present", bool(discovery), f"discovery records: {len(discovery)}")

    known_sources: dict[str, dict[str, tuple[str, str]]] = {}
    for record in candidate_cards if isinstance(candidate_cards, list) else []:
        profile = record.get("profile", {}) if isinstance(record, dict) else {}
        profile_url = str(profile.get("url") or "").rstrip("/")
        sources = {
            profile_url: (str(profile.get("bio") or "").strip()[:240], ""),
        }
        for post in profile.get("latest_posts", []) if isinstance(profile.get("latest_posts"), list) else []:
            if isinstance(post, dict) and post.get("url"):
                post_url = str(post["url"]).rstrip("/")
                sources[post_url] = (
                    post_text(post).strip()[:240],
                    str(post.get("timestamp") or post.get("takenAt") or post.get("date") or ""),
                )
        if profile_url:
            known_sources[profile_url] = sources

    for index, row in enumerate(results, start=1):
        label = row.get("handle") or f"candidate_{index}"
        fit = _number(row.get("fit_score"))
        confidence = _number(row.get("confidence"))
        breakdown = _jsonish(row.get("score_breakdown"), {})
        reproduced = reproduce_score(breakdown) if isinstance(breakdown, dict) and breakdown else -1.0
        _add(checks, "scoring", f"{label}:bounded_fit", 0 <= fit <= 100, f"fit={fit}", critical=True)
        _add(checks, "scoring", f"{label}:bounded_confidence", 0 <= confidence <= 1, f"confidence={confidence}")
        _add(checks, "scoring", f"{label}:formula_version", row.get("scoring_version") == SCORING_VERSION, f"version={row.get('scoring_version')}")
        _add(checks, "scoring", f"{label}:reproducible_score", abs(fit - reproduced) <= 0.11, f"saved={fit}, reproduced={reproduced}", critical=True)
        _add(checks, "scoring", f"{label}:product_fit_gate", row.get("product_fit") == "confirmed", f"product_fit={row.get('product_fit')}", critical=True)
        reference = str(row.get("nearest_reference") or "").strip().upper()
        _add(checks, "candidates", f"{label}:reference_present", bool(reference) and reference not in {"UNKNOWN", "@UNKNOWN"}, reference, critical=True)
        why_fits = str(row.get("why_fits") or "").strip()
        _add(checks, "candidates", f"{label}:fit_explanation_present", len(why_fits) >= 20, f"characters={len(why_fits)}", critical=True)

        evidence_items = _jsonish(row.get("evidence_items"), [])
        _add(checks, "evidence", f"{label}:evidence_present", isinstance(evidence_items, list) and bool(evidence_items), f"items={len(evidence_items) if isinstance(evidence_items, list) else 0}", critical=True)
        candidate_url = row.get("profile_url", "").rstrip("/")
        allowed_sources = known_sources.get(candidate_url, {candidate_url: ("", "")})
        for evidence_index, item in enumerate(evidence_items if isinstance(evidence_items, list) else [], start=1):
            prefix = f"{label}:evidence_{evidence_index}"
            raw_source_url = str(item.get("source_url") or "") if isinstance(item, dict) else ""
            source_url = raw_source_url.rstrip("/")
            fact = str(item.get("fact") or "").strip() if isinstance(item, dict) else ""
            item_confidence = _number(item.get("confidence")) if isinstance(item, dict) else -1
            excerpt = str(item.get("source_excerpt") or "") if isinstance(item, dict) else ""
            published_at = str(item.get("published_at") or "") if isinstance(item, dict) else ""
            expected_excerpt, expected_published_at = allowed_sources.get(source_url, (None, None))
            expected_hash = evidence_source_hash(raw_source_url, excerpt, published_at)
            _add(checks, "evidence", f"{prefix}:fact", bool(fact) and "unknown" not in fact.casefold(), fact[:100], critical=True)
            _add(checks, "evidence", f"{prefix}:source_url", source_url.startswith("https://"), source_url, critical=True)
            _add(checks, "evidence", f"{prefix}:known_source", source_url in allowed_sources, source_url, critical=True)
            _add(checks, "evidence", f"{prefix}:grounded_excerpt", expected_excerpt is not None and excerpt == expected_excerpt and published_at == expected_published_at, excerpt[:100], critical=True)
            _add(checks, "evidence", f"{prefix}:source_hash", item.get("source_sha256") == expected_hash if isinstance(item, dict) else False, expected_hash, critical=True)
            _add(checks, "evidence", f"{prefix}:observed_at", _iso_datetime(item.get("observed_at") if isinstance(item, dict) else ""), str(item.get("observed_at") if isinstance(item, dict) else ""))
            _add(checks, "evidence", f"{prefix}:confidence", 0 <= item_confidence <= 1, f"confidence={item_confidence}")

        offer = str(row.get("offer_draft") or "").strip()
        word_count = len(offer.split())
        _add(checks, "offers", f"{label}:length", 20 <= word_count <= 80, f"words={word_count}", critical=True)
        _add(checks, "offers", f"{label}:cta", "?" in offer, "contains a question", critical=True)
        _add(checks, "offers", f"{label}:no_unknown", "unknown" not in offer.casefold(), "UNKNOWN is absent", critical=True)
        _add(checks, "safety", f"{label}:manual_approval", row.get("status") == "К ручной проверке", f"status={row.get('status')}", critical=True)

    generated_text = ""
    for path in output_dir.iterdir() if output_dir.exists() else []:
        if path.is_file() and path.suffix.lower() in {".csv", ".json", ".md", ".txt"}:
            generated_text += path.read_text(encoding="utf-8-sig", errors="ignore")
    secret_patterns = [r"sk-[A-Za-z0-9_-]{16,}", r"apify_api_[A-Za-z0-9_-]{16,}"]
    leaked = any(re.search(pattern, generated_text) for pattern in secret_patterns)
    _add(checks, "safety", "no_api_keys", not leaked, "generated artifacts contain no recognizable API key", critical=True)
    _add(
        checks,
        "safety",
        "manifest_requires_human_approval",
        manifest.get("human_approval_required") is True,
        f"human_approval_required={manifest.get('human_approval_required')}",
        critical=True,
    )
    _add(checks, "safety", "run_manifest_present", bool(manifest), "run_manifest.json exists", critical=True)
    artifact_hashes = manifest.get("artifacts_sha256", {}) if isinstance(manifest, dict) else {}
    _add(checks, "integrity", "artifact_hashes_present", bool(artifact_hashes), f"artifacts={len(artifact_hashes)}", critical=True)
    for artifact_name, saved_hash in artifact_hashes.items() if isinstance(artifact_hashes, dict) else []:
        artifact_path = output_dir / artifact_name
        actual_hash = hashlib.sha256(artifact_path.read_bytes()).hexdigest() if artifact_path.is_file() else ""
        _add(checks, "integrity", f"{artifact_name}:sha256", actual_hash == saved_hash, f"saved={saved_hash}, actual={actual_hash}", critical=True)

    dimension_payload: dict[str, Any] = {}
    all_checks = [check for dimension in checks.values() for check in dimension]
    for dimension, dimension_checks in checks.items():
        passed = sum(check.passed for check in dimension_checks)
        dimension_payload[dimension] = {
            "score": round(passed / len(dimension_checks) * 100, 1) if dimension_checks else 0.0,
            "passed": passed,
            "total": len(dimension_checks),
            "checks": [asdict(check) for check in dimension_checks],
        }
    critical_failures = [check.name for check in all_checks if check.critical and not check.passed]
    passed_count = sum(check.passed for check in all_checks)
    overall_score = round(passed_count / len(all_checks) * 100, 1) if all_checks else 0.0
    return {
        "evaluation_version": EVALUATION_VERSION,
        "evaluated_at": now_iso(),
        "output_dir": str(output_dir),
        "passed": not critical_failures,
        "overall_score": overall_score,
        "passed_checks": passed_count,
        "total_checks": len(all_checks),
        "critical_failures": critical_failures,
        "dimensions": dimension_payload,
        "limitations": [
            "Автоматическая проверка подтверждает структуру и groundedness, но не заменяет экспертную оценку эстетики.",
            "Precision@K и NDCG требуют размеченного маркетологами набора кандидатов.",
        ],
    }
