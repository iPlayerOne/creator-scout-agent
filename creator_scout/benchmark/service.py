"""Blinded human benchmark datasets and ranking metrics."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BENCHMARK_SCHEMA_VERSION = "1.0.0"
REJECT_REASONS = {
    "wrong_aesthetic",
    "wrong_content",
    "wrong_audience",
    "wrong_product_fit",
    "corporate_or_shop",
    "insufficient_evidence",
    "other",
    "none",
}
PRODUCT_FIT_LABELS = {"yes", "no", "unknown"}


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def _dataset_version(output_dir: Path) -> str:
    digest = hashlib.sha256(BENCHMARK_SCHEMA_VERSION.encode())
    for name in ("candidate_cards.json", "discovery_raw.csv", "results.csv"):
        path = output_dir / name
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def build_benchmark_pool(output_dir: Path, *, max_items: int = 50) -> dict[str, Any]:
    """Build a deterministic mix of finalists, boundary cases, and rejects."""
    cards = _read_json(output_dir / "candidate_cards.json", [])
    discovery = {row.get("identity", ""): row for row in _read_csv(output_dir / "discovery_raw.csv")}
    results = _read_csv(output_dir / "results.csv")
    finalist_urls = {row.get("profile_url", "").rstrip("/") for row in results}
    version = _dataset_version(output_dir)
    items: list[dict[str, Any]] = []
    for record in cards if isinstance(cards, list) else []:
        profile = record.get("profile", {}) if isinstance(record, dict) else {}
        card = record.get("card", {}) if isinstance(record, dict) else {}
        username = str(profile.get("username") or "").strip()
        platform = str(profile.get("platform") or "instagram").strip().lower()
        external_id = str(profile.get("external_id") or "").strip()
        identity = f"{platform}:{external_id}" if platform != "instagram" and external_id else username
        audit = discovery.get(identity, {})
        profile_url = str(profile.get("url") or "").strip()
        if not profile_url or not username:
            continue
        try:
            fit_score = float(audit.get("fit_score"))
        except (TypeError, ValueError):
            fit_score = -1.0
        selected = profile_url.rstrip("/") in finalist_urls
        source_group = "selected" if selected else "boundary" if fit_score >= 0 else "rejected"
        posts = []
        for post in profile.get("latest_posts", []) if isinstance(profile.get("latest_posts"), list) else []:
            if not isinstance(post, dict):
                continue
            posts.append({
                "caption": str(post.get("caption") or post.get("text") or "")[:500],
                "url": str(post.get("url") or ""),
                "thumbnail_url": str(post.get("displayUrl") or post.get("thumbnail") or ""),
            })
        item_id = hashlib.sha256(f"{version}:{profile_url}".encode()).hexdigest()[:16]
        items.append({
            "item_id": item_id,
            "profile_url": profile_url,
            "handle": f"@{username}" if not username.startswith("@") else username,
            "platform": platform,
            "full_name": str(profile.get("full_name") or ""),
            "bio": str(profile.get("bio") or ""),
            "followers": profile.get("followers"),
            "posts": posts[:4],
            "image_key": str(profile.get("image_key") or username),
            "source_group": source_group,
            "fit_score": fit_score,
            "model_selected": selected,
            "model_rejection_reason": str(audit.get("rejection_reason") or card.get("exclusion_reason") or ""),
        })

    scored = sorted((item for item in items if item["fit_score"] >= 0), key=lambda item: item["fit_score"], reverse=True)
    for position, item in enumerate(scored, start=1):
        item["model_rank"] = position
    for item in items:
        item.setdefault("model_rank", 10**9)

    groups = {
        "selected": sorted((item for item in items if item["source_group"] == "selected"), key=lambda item: item["model_rank"]),
        "boundary": sorted((item for item in items if item["source_group"] == "boundary"), key=lambda item: item["model_rank"]),
        "rejected": sorted(
            (item for item in items if item["source_group"] == "rejected"),
            key=lambda item: hashlib.sha256(f"{version}:{item['item_id']}".encode()).hexdigest(),
        ),
    }
    sampled: list[dict[str, Any]] = []
    while len(sampled) < max_items and any(groups.values()):
        for name in ("selected", "boundary", "rejected"):
            if groups[name] and len(sampled) < max_items:
                sampled.append(groups[name].pop(0))
    sampled.sort(key=lambda item: hashlib.sha256(f"blind:{version}:{item['item_id']}".encode()).hexdigest())
    return {
        "schema_version": BENCHMARK_SCHEMA_VERSION,
        "dataset_version": version,
        "items": sampled,
        "counts": dict(Counter(item["source_group"] for item in sampled)),
    }


@dataclass(frozen=True)
class BenchmarkLabel:
    run_id: str
    dataset_version: str
    item_id: str
    annotator_id: str
    relevance: int
    visual_fit: int
    content_fit: int
    audience_fit: int
    product_fit: str
    reject_reason: str
    note: str
    labelled_at: str


class BenchmarkRepository:
    def __init__(self, database_path: Path):
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS benchmark_labels (
                    run_id TEXT NOT NULL,
                    dataset_version TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    annotator_id TEXT NOT NULL,
                    relevance INTEGER NOT NULL CHECK(relevance BETWEEN 0 AND 3),
                    visual_fit INTEGER NOT NULL CHECK(visual_fit BETWEEN 0 AND 4),
                    content_fit INTEGER NOT NULL CHECK(content_fit BETWEEN 0 AND 4),
                    audience_fit INTEGER NOT NULL CHECK(audience_fit BETWEEN 0 AND 4),
                    product_fit TEXT NOT NULL CHECK(product_fit IN ('yes', 'no', 'unknown')),
                    reject_reason TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    labelled_at TEXT NOT NULL,
                    PRIMARY KEY (run_id, dataset_version, item_id, annotator_id)
                );
                """
            )

    def save(self, label: BenchmarkLabel) -> BenchmarkLabel:
        if not all(0 <= value <= limit for value, limit in (
            (label.relevance, 3), (label.visual_fit, 4), (label.content_fit, 4), (label.audience_fit, 4)
        )):
            raise ValueError("benchmark scores are outside their allowed range")
        if label.product_fit not in PRODUCT_FIT_LABELS or label.reject_reason not in REJECT_REASONS:
            raise ValueError("unsupported benchmark label")
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO benchmark_labels VALUES
                    (:run_id, :dataset_version, :item_id, :annotator_id, :relevance,
                     :visual_fit, :content_fit, :audience_fit, :product_fit,
                     :reject_reason, :note, :labelled_at)
                ON CONFLICT(run_id, dataset_version, item_id, annotator_id) DO UPDATE SET
                    relevance=excluded.relevance, visual_fit=excluded.visual_fit,
                    content_fit=excluded.content_fit, audience_fit=excluded.audience_fit,
                    product_fit=excluded.product_fit, reject_reason=excluded.reject_reason,
                    note=excluded.note, labelled_at=excluded.labelled_at
                """,
                asdict(label),
            )
        return label

    def labels(self, run_id: str, dataset_version: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM benchmark_labels WHERE run_id = ? AND dataset_version = ?",
                (run_id, dataset_version),
            ).fetchall()
        return [dict(row) for row in rows]


def new_label(**values: Any) -> BenchmarkLabel:
    return BenchmarkLabel(**values, labelled_at=datetime.now(timezone.utc).isoformat())


def _ndcg(relevances: list[int], k: int) -> float:
    actual = relevances[:k]
    dcg = sum((2**relevance - 1) / math.log2(rank + 2) for rank, relevance in enumerate(actual))
    ideal = sorted(relevances, reverse=True)[:k]
    idcg = sum((2**relevance - 1) / math.log2(rank + 2) for rank, relevance in enumerate(ideal))
    return round(dcg / idcg, 3) if idcg else 0.0


def _cohen_kappa(first: list[bool], second: list[bool]) -> float | None:
    if len(first) != len(second) or not first:
        return None
    observed = sum(a == b for a, b in zip(first, second)) / len(first)
    first_yes = sum(first) / len(first)
    second_yes = sum(second) / len(second)
    expected = first_yes * second_yes + (1 - first_yes) * (1 - second_yes)
    return round((observed - expected) / (1 - expected), 3) if expected < 1 else 1.0


def benchmark_summary(pool: dict[str, Any], labels: list[dict[str, Any]]) -> dict[str, Any]:
    items = pool["items"]
    by_annotator: dict[str, dict[str, dict[str, Any]]] = {}
    for label in labels:
        by_annotator.setdefault(label["annotator_id"], {})[label["item_id"]] = label
    annotators: dict[str, Any] = {}
    item_by_id = {item["item_id"]: item for item in items}
    model_order = sorted(items, key=lambda item: item["model_rank"])
    for annotator_id, labels_by_item in by_annotator.items():
        coverage = len(labels_by_item) / len(items) if items else 0.0
        payload: dict[str, Any] = {
            "labelled": len(labels_by_item),
            "total": len(items),
            "coverage": round(coverage, 3),
            "complete": len(labels_by_item) == len(items) and bool(items),
        }
        if payload["complete"]:
            relevances = [int(labels_by_item[item["item_id"]]["relevance"]) for item in model_order]
            binary = [value >= 2 for value in relevances]
            k5 = min(5, len(binary))
            k20 = min(20, len(binary))
            payload.update({
                "precision_at_5": round(sum(binary[:k5]) / k5, 3) if k5 else 0.0,
                "ndcg_at_5": _ndcg(relevances, k5),
                "pool_recall_at_20": round(sum(binary[:k20]) / sum(binary), 3) if sum(binary) else 0.0,
                "relevant_total": sum(binary),
                "rejection_reasons": dict(Counter(
                    label["reject_reason"]
                    for label in labels_by_item.values()
                    if int(label["relevance"]) < 2
                )),
            })
        annotators[annotator_id] = payload

    agreement = None
    ids = sorted(by_annotator)
    if len(ids) >= 2:
        shared = sorted(set(by_annotator[ids[0]]) & set(by_annotator[ids[1]]) & set(item_by_id))
        agreement = {
            "annotators": ids[:2],
            "shared_items": len(shared),
            "cohen_kappa": _cohen_kappa(
                [int(by_annotator[ids[0]][item]["relevance"]) >= 2 for item in shared],
                [int(by_annotator[ids[1]][item]["relevance"]) >= 2 for item in shared],
            ),
        }
    return {
        "schema_version": BENCHMARK_SCHEMA_VERSION,
        "dataset_version": pool["dataset_version"],
        "pool_size": len(items),
        "pool_counts": pool["counts"],
        "annotators": annotators,
        "agreement": agreement,
    }
