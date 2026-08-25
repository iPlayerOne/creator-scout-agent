"""Deterministic comparison of two model runs over one candidate pool."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .service import BenchmarkRepository

EXPERIMENT_SCHEMA_VERSION = "1.0.0"


def _json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _identity(row: dict[str, Any]) -> str:
    return str(row.get("profile_url") or row.get("identity") or row.get("handle") or "").rstrip("/").casefold()


def _profile_identity(profile: dict[str, Any]) -> str:
    platform = str(profile.get("platform") or "instagram").strip().casefold()
    external_id = str(profile.get("external_id") or "").strip().casefold()
    username = str(profile.get("username") or "").strip().lstrip("@").casefold()
    return f"{platform}:{external_id or username}"


def _row_profile_identity(row: dict[str, Any]) -> str:
    platform = str(row.get("platform") or "instagram").strip().casefold()
    raw = str(row.get("identity") or row.get("handle") or "").strip().lstrip("@").casefold()
    if platform != "instagram" and raw.startswith(f"{platform}:"):
        return raw
    if not raw and row.get("profile_url"):
        raw = urlparse(str(row["profile_url"])).path.strip("/").split("/")[-1].casefold()
    return f"{platform}:{raw}"


def load_arm(output_dir: Path) -> dict[str, Any]:
    manifest = _json(output_dir / "run_manifest.json", {})
    usage = _json(output_dir / "usage.json", {})
    discovery = _csv(output_dir / "discovery_raw.csv")
    results = _csv(output_dir / "results.csv")
    candidate_cards = _json(output_dir / "candidate_cards.json", [])
    input_pool = sorted({
        str(record.get("profile", {}).get("username") or "").strip().casefold()
        for record in candidate_cards
        if isinstance(record, dict) and isinstance(record.get("profile"), dict)
        and str(record.get("profile", {}).get("username") or "").strip()
    })
    scores: dict[str, float] = {}
    for row in discovery:
        identity = _identity(row)
        try:
            score = float(row.get("fit_score") or "")
        except ValueError:
            continue
        if identity:
            scores[identity] = score
    finalists = [_identity(row) for row in results if _identity(row)]
    return {
        "directory": str(output_dir),
        "run_id": manifest.get("run_id", output_dir.name),
        "models": manifest.get("models", {}),
        "duration_seconds": manifest.get("duration_seconds"),
        "counts": manifest.get("counts", {}),
        "usage": usage.get("totals", {}),
        "input_pool": input_pool,
        "scores": scores,
        "finalists": finalists,
    }


def compare_arms(baseline: dict[str, Any], challenger: dict[str, Any], *, top_k: int = 5) -> dict[str, Any]:
    baseline_scores = baseline["scores"]
    challenger_scores = challenger["scores"]
    common = sorted(set(baseline_scores) & set(challenger_scores))
    baseline_top = baseline["finalists"][:top_k]
    challenger_top = challenger["finalists"][:top_k]
    overlap = set(baseline_top) & set(challenger_top)
    deltas = [
        {
            "identity": identity,
            "baseline_score": baseline_scores[identity],
            "challenger_score": challenger_scores[identity],
            "delta": round(challenger_scores[identity] - baseline_scores[identity], 3),
        }
        for identity in common
    ]
    deltas.sort(key=lambda row: abs(row["delta"]), reverse=True)
    baseline_cost = float(baseline.get("usage", {}).get("estimated_usd") or 0)
    challenger_cost = float(challenger.get("usage", {}).get("estimated_usd") or 0)
    baseline_duration = float(baseline.get("duration_seconds") or 0)
    challenger_duration = float(challenger.get("duration_seconds") or 0)
    return {
        "schema_version": "1.0.0",
        "same_input_pool": set(baseline.get("input_pool", [])) == set(challenger.get("input_pool", [])),
        "input_candidates": len(set(baseline.get("input_pool", [])) | set(challenger.get("input_pool", []))),
        "same_scored_pool": set(baseline_scores) == set(challenger_scores),
        "common_scored_candidates": len(common),
        "top_k": top_k,
        "top_k_overlap": len(overlap),
        "top_k_jaccard": round(len(overlap) / len(set(baseline_top) | set(challenger_top)), 3)
        if baseline_top or challenger_top else 1.0,
        "baseline_only_finalists": [item for item in baseline_top if item not in overlap],
        "challenger_only_finalists": [item for item in challenger_top if item not in overlap],
        "largest_score_deltas": deltas[:10],
        "cost_reduction": round(1 - challenger_cost / baseline_cost, 3) if baseline_cost else None,
        "duration_reduction": round(1 - challenger_duration / baseline_duration, 3) if baseline_duration else None,
        "baseline": {key: value for key, value in baseline.items() if key not in {"scores", "input_pool"}},
        "challenger": {key: value for key, value in challenger.items() if key not in {"scores", "input_pool"}},
        "quality_status": "pending_human_labels",
        "quality_note": (
            "Overlap measures model stability, not quality. Choose a winner only "
            "after blind human labels are applied to this shared profile pool."
        ),
    }


def markdown_report(comparison: dict[str, Any]) -> str:
    baseline = comparison["baseline"]
    challenger = comparison["challenger"]
    lines = [
        "# Model comparison",
        "",
        f"- Same input pool: `{comparison['same_input_pool']}` ({comparison['input_candidates']} candidates)",
        f"- Same scored pool: `{comparison['same_scored_pool']}`",
        f"- Common scored candidates: {comparison['common_scored_candidates']}",
        f"- Top-{comparison['top_k']} overlap: {comparison['top_k_overlap']}",
        f"- Top-{comparison['top_k']} Jaccard: {comparison['top_k_jaccard']}",
        f"- Baseline models: `{json.dumps(baseline['models'], ensure_ascii=False)}`",
        f"- Challenger models: `{json.dumps(challenger['models'], ensure_ascii=False)}`",
        f"- Baseline measured API cost: `${baseline.get('usage', {}).get('estimated_usd', 0):.4f}`",
        f"- Challenger measured API cost: `${challenger.get('usage', {}).get('estimated_usd', 0):.4f}`",
        f"- Measured cost reduction: `{comparison.get('cost_reduction')}`",
        f"- Duration reduction: `{comparison.get('duration_reduction')}`",
        "",
        "> This report measures behavior and measured marginal cost. It does not declare a winner before human labels.",
        "",
        "## Largest score changes",
        "",
        "| Candidate | Baseline | Challenger | Delta |",
        "|---|---:|---:|---:|",
    ]
    for row in comparison["largest_score_deltas"]:
        lines.append(
            f"| {row['identity']} | {row['baseline_score']:.1f} | "
            f"{row['challenger_score']:.1f} | {row['delta']:+.1f} |"
        )
    return "\n".join(lines) + "\n"


def _experiment_directory(root: Path) -> Path:
    if not (root / "baseline" / "candidate_cards.json").is_file():
        raise FileNotFoundError("model comparison baseline is missing")
    if not (root / "challenger" / "candidate_cards.json").is_file():
        raise FileNotFoundError("model comparison challenger is missing")
    return root


def build_experiment_pool(root: Path) -> dict[str, Any]:
    """Build one blind pool from raw profiles shared by both model arms."""
    root = _experiment_directory(root)
    profiles: dict[str, dict[str, Any]] = {}
    arm_inputs: dict[str, set[str]] = {}
    for arm in ("baseline", "challenger"):
        records = _json(root / arm / "candidate_cards.json", [])
        arm_ids: set[str] = set()
        for record in records if isinstance(records, list) else []:
            profile = record.get("profile") if isinstance(record, dict) else None
            if not isinstance(profile, dict):
                continue
            identity = _profile_identity(profile)
            if identity.endswith(":"):
                continue
            profiles.setdefault(identity, profile)
            arm_ids.add(identity)
        arm_inputs[arm] = arm_ids

    canonical_profiles = [
        {"identity": identity, "profile": profiles[identity]}
        for identity in sorted(profiles)
    ]
    digest = hashlib.sha256(EXPERIMENT_SCHEMA_VERSION.encode())
    digest.update(json.dumps(canonical_profiles, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
    dataset_version = digest.hexdigest()[:16]
    items: list[dict[str, Any]] = []
    for record in canonical_profiles:
        identity = record["identity"]
        profile = record["profile"]
        posts = []
        for post in profile.get("latest_posts", []) if isinstance(profile.get("latest_posts"), list) else []:
            if not isinstance(post, dict):
                continue
            posts.append({
                "caption": str(post.get("caption") or post.get("text") or "")[:500],
                "url": str(post.get("url") or ""),
                "thumbnail_url": str(post.get("displayUrl") or post.get("thumbnailUrl") or post.get("thumbnail") or ""),
            })
        username = str(profile.get("username") or identity.split(":", 1)[-1])
        items.append({
            "item_id": hashlib.sha256(f"{dataset_version}:{identity}".encode()).hexdigest()[:16],
            "identity": identity,
            "profile_url": str(profile.get("url") or ""),
            "handle": username if username.startswith("@") else f"@{username}",
            "platform": str(profile.get("platform") or "instagram"),
            "full_name": str(profile.get("full_name") or ""),
            "bio": str(profile.get("bio") or ""),
            "followers": profile.get("followers"),
            "posts": posts[:4],
            "image_key": username,
        })
    items.sort(key=lambda item: hashlib.sha256(f"blind:{dataset_version}:{item['identity']}".encode()).hexdigest())
    return {
        "schema_version": EXPERIMENT_SCHEMA_VERSION,
        "experiment_id": f"model-ab:{root.name}"[:64],
        "dataset_version": dataset_version,
        "same_input_pool": arm_inputs.get("baseline") == arm_inputs.get("challenger"),
        "items": items,
    }


def _arm_order(output_dir: Path) -> tuple[list[str], set[str]]:
    scored: list[tuple[str, float]] = []
    for row in _csv(output_dir / "discovery_raw.csv"):
        try:
            score = float(row.get("fit_score") or "")
        except ValueError:
            continue
        scored.append((_row_profile_identity(row), score))
    scored.sort(key=lambda value: value[1], reverse=True)
    finalists = {_row_profile_identity(row) for row in _csv(output_dir / "results.csv")}
    return [identity for identity, _score in scored], finalists


def _ndcg_for_order(order: list[str], relevances: dict[str, int], k: int = 5) -> float:
    actual = [relevances.get(identity, 0) for identity in order[:k]]
    actual.extend([0] * (k - len(actual)))
    dcg = sum((2**value - 1) / math.log2(rank + 2) for rank, value in enumerate(actual))
    ideal = sorted(relevances.values(), reverse=True)[:k]
    ideal.extend([0] * (k - len(ideal)))
    idcg = sum((2**value - 1) / math.log2(rank + 2) for rank, value in enumerate(ideal))
    return round(dcg / idcg, 3) if idcg else 0.0


def experiment_metrics(
    root: Path,
    pool: dict[str, Any],
    labels: list[dict[str, Any]],
    annotator_id: str,
) -> dict[str, Any]:
    own = {label["item_id"]: label for label in labels if label["annotator_id"] == annotator_id}
    item_by_id = {item["item_id"]: item for item in pool["items"]}
    complete = bool(item_by_id) and len(own) == len(item_by_id)
    progress: dict[str, Any] = {
        "labelled": len(own),
        "total": len(item_by_id),
        "coverage": round(len(own) / len(item_by_id), 3) if item_by_id else 0.0,
        "complete": complete,
    }
    if not complete:
        return {"progress": progress, "summary": None}

    relevances = {
        item_by_id[item_id]["identity"]: int(label["relevance"])
        for item_id, label in own.items()
    }
    relevant = {identity for identity, value in relevances.items() if value >= 2}
    arms: dict[str, Any] = {}
    for arm in ("baseline", "challenger"):
        order, finalists = _arm_order(root / arm)
        top = order[:5]
        top_relevant = sum(identity in relevant for identity in top)
        selected_relevant = len(finalists & relevant)
        total_relevant = len(relevant)
        arms[arm] = {
            "precision_at_5": round(top_relevant / 5, 3),
            "ndcg_at_5": _ndcg_for_order(order, relevances, 5),
            "shortlist_size": len(finalists),
            "shortlist_precision": round(selected_relevant / len(finalists), 3) if finalists else 0.0,
            "shortlist_pool_recall": round(selected_relevant / total_relevant, 3) if total_relevant else 0.0,
            "false_negative_rate": round(len(relevant - finalists) / total_relevant, 3) if total_relevant else 0.0,
            "prefilter_false_negative_rate": round(len(relevant - set(order)) / total_relevant, 3) if total_relevant else 0.0,
        }
    return {
        "progress": progress,
        "summary": {
            "relevant_total": len(relevant),
            "uncertain_total": sum(value == 1 for value in relevances.values()),
            "arms": arms,
        },
    }


def experiment_payload(
    root: Path,
    repository: BenchmarkRepository,
    annotator_id: str,
    *,
    image_url: Any,
) -> dict[str, Any]:
    pool = build_experiment_pool(root)
    labels = repository.labels(pool["experiment_id"], pool["dataset_version"])
    own = {label["item_id"]: label for label in labels if label["annotator_id"] == annotator_id}
    metrics = experiment_metrics(root, pool, labels, annotator_id)
    public_items = []
    for item in pool["items"]:
        public = {key: value for key, value in item.items() if key != "identity"}
        public["image_url"] = image_url(item)
        public["label"] = own.get(item["item_id"])
        public_items.append(public)
    comparison = _json(root / "comparison.json", {})
    return {
        "kind": "model_comparison",
        "run_id": pool["experiment_id"],
        "dataset_version": pool["dataset_version"],
        "annotator_id": annotator_id,
        "items": public_items,
        "progress": metrics["progress"],
        "summary": metrics["summary"],
        "arm_models": {
            "baseline": comparison.get("baseline", {}).get("models", {}),
            "challenger": comparison.get("challenger", {}).get("models", {}),
        },
        "blind": True,
    }
