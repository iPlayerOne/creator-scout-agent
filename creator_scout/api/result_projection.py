"""Read-only projection from pipeline artifacts to the dashboard contract."""

from __future__ import annotations

import csv
import json
import re
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..benchmark.feedback import FeedbackRepository
from ..runs.quality import finalist_completeness


@dataclass(frozen=True)
class DashboardProjectionConfig:
    web_dir: Path
    web_cache_dir: Path
    redact_brand: bool
    campaign_brand_name: str
    public_brand_label: str = "бренд"


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def parse_json_field(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return value


def parse_optional_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def redact_brand_for_public_view(value: Any, config: DashboardProjectionConfig) -> Any:
    """Hide the campaign brand in public text without modifying run artifacts."""
    if not config.redact_brand or not isinstance(value, str):
        return value
    brands = dict.fromkeys(filter(None, (config.campaign_brand_name, "Demo Fashion Brand")))
    for brand in brands:
        escaped = re.escape(brand)
        value = re.sub(
            rf"\bиз команды\s+{escaped}\b",
            lambda match: "Из команды бренда" if match.group(0)[0].isupper() else "из команды бренда",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(
            rf"\bмы\s+{escaped}\b",
            lambda match: "Мы представляем бренд" if match.group(0)[0].isupper() else "мы представляем бренд",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(
            rf"\bя\s+из\s+{escaped}\b",
            lambda match: "Я представляю бренд" if match.group(0)[0].isupper() else "я представляю бренд",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(rf"\bбренд\s+{escaped}\b", "бренд", value, flags=re.IGNORECASE)
        value = re.sub(escaped, config.public_brand_label, value, flags=re.IGNORECASE)
    return value


def engagement_summary(profile_cards: list[dict[str, Any]]) -> dict[str, Any]:
    values = []
    for record in profile_cards:
        if not record.get("included_in_portrait"):
            continue
        value = parse_optional_float(record.get("card", {}).get("engagement_median_pct"))
        if value is not None:
            values.append(value)
    if not values:
        return {"median": "UNKNOWN", "range": "UNKNOWN", "sample_size": 0}
    return {
        "median": round(statistics.median(values), 2),
        "range": f"{min(values):.2f}–{max(values):.2f}%",
        "sample_size": len(values),
    }


def feedback_metrics(
    run_id: str,
    output_dir: Path,
    feedback: FeedbackRepository,
) -> dict[str, Any]:
    candidate_count = len(read_csv_rows(output_dir / "results.csv"))
    return feedback.summary(run_id, k=min(5, candidate_count) if candidate_count else 5)


def candidate_media(
    *,
    local_url: str,
    local_exists: bool,
    showcase_url: str,
    showcase_exists: bool,
    remote_url: str,
) -> dict[str, str]:
    if local_exists:
        return {"url": local_url, "status": "available", "source": "run_cache", "reason": ""}
    if showcase_exists:
        return {"url": showcase_url, "status": "available", "source": "showcase_cache", "reason": ""}
    if remote_url:
        return {
            "url": remote_url,
            "status": "remote_only",
            "source": "provider_preview",
            "reason": "preview_not_cached",
        }
    return {"url": "", "status": "unavailable", "source": "none", "reason": "no_public_media"}


def build_result_payload(
    output_dir: Path,
    *,
    showcase: bool,
    run_id: str,
    feedback: FeedbackRepository,
    config: DashboardProjectionConfig,
) -> dict[str, Any]:
    """Build the stable JSON view consumed by the browser from immutable run files."""
    results = read_csv_rows(output_dir / "results.csv")
    discovery = read_csv_rows(output_dir / "discovery_raw.csv")
    excluded = read_csv_rows(output_dir / "excluded.csv")
    seeds = read_csv_rows(output_dir / "cleaned_seed_profiles.csv")
    portrait = json.loads((output_dir / "portrait.json").read_text(encoding="utf-8"))
    cards_path = output_dir / "profile_cards.json"
    profile_cards = json.loads(cards_path.read_text(encoding="utf-8")) if cards_path.exists() else []
    candidate_cards_path = output_dir / "candidate_cards.json"
    candidate_cards = json.loads(candidate_cards_path.read_text(encoding="utf-8")) if candidate_cards_path.exists() else []
    candidate_records_by_url = {
        str(record.get("profile", {}).get("url") or "").rstrip("/"): record
        for record in candidate_cards
        if isinstance(record, dict) and isinstance(record.get("profile"), dict)
    }
    manifest_path = output_dir / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    public_run_id = "showcase" if showcase else run_id
    feedback_by_url = feedback.latest_for_run(public_run_id)
    candidates = []
    for rank, row in enumerate(results, start=1):
        handle = row.get("handle", "").lstrip("@")
        platform = (row.get("platform") or "instagram").lower()
        image_key = row.get("image_key") or handle
        showcase_image = config.web_dir / "assets" / "candidates" / f"{handle}.jpg"
        image_path = config.web_cache_dir / "contact_sheets" / f"{image_key}.jpg"
        record = candidate_records_by_url.get(str(row.get("profile_url") or "").rstrip("/"), {})
        posts = record.get("profile", {}).get("latest_posts", []) if isinstance(record, dict) else []
        remote_preview = next(
            (
                str(post.get("displayUrl") or post.get("thumbnail") or "")
                for post in posts
                if isinstance(post, dict)
                and str(post.get("displayUrl") or post.get("thumbnail") or "").startswith("https://")
            ),
            "",
        )
        media = candidate_media(
            local_url=f"/api/runs/{run_id}/media/{image_key}",
            local_exists=not showcase and image_path.exists(),
            showcase_url=f"/assets/candidates/{handle}.jpg",
            showcase_exists=showcase_image.exists(),
            remote_url="" if showcase else remote_preview,
        )
        candidate = {
            **row,
            "offer_draft": redact_brand_for_public_view(row.get("offer_draft", ""), config),
            "platform": platform,
            "evidence": parse_json_field(row.get("evidence", "")),
            "evidence_items": parse_json_field(row.get("evidence_items", "")) or [],
            "score_breakdown": parse_json_field(row.get("score_breakdown", "")) or {},
            "risks_and_checks": parse_json_field(row.get("risks_and_checks", "")),
            "personalization_post_urls": parse_json_field(row.get("personalization_post_urls", "")) or [],
            "image_url": media["url"],
            "media": media,
            "rank": rank,
            "feedback": feedback_by_url.get(row.get("profile_url", "")),
        }
        candidate["completeness"] = finalist_completeness(candidate)
        candidates.append(candidate)

    fetched = len(seeds)
    included = sum(row.get("included_in_portrait", "").lower() == "true" for row in seeds)
    return {
        "run_id": public_run_id,
        "run_kind": "showcase" if showcase else "custom",
        "source_label": "Synthetic demo · референсные профили" if showcase else "Пользовательская референсная база",
        "stats": {
            "input": fetched + sum("Провайдер не вернул" in row.get("reason", "") for row in excluded),
            "fetched": fetched,
            "included": included,
            "discovered": len(discovery),
            "finalists": len(candidates),
        },
        "portrait": portrait,
        "engagement": engagement_summary(profile_cards),
        "feedback_summary": feedback_metrics(public_run_id, output_dir, feedback),
        "quality_gate": manifest.get("quality_gate", {"status": "unknown"}),
        "candidates": candidates,
        "discovery": discovery,
        "excluded": excluded,
        "stages": [
            {"key": "input", "title": "Исходная база", "detail": "Google Sheets и нормализация ссылок"},
            {"key": "enrichment", "title": "Публичные профили", "detail": "Bio, публикации, метрики и визуальные коллажи"},
            {"key": "curation", "title": "Очистка базы", "detail": "Бренды, магазины, закрытые профили и выбросы"},
            {"key": "portrait", "title": "Портрет", "detail": "Повторяющиеся визуальные и содержательные признаки"},
            {"key": "discovery", "title": "Поиск", "detail": "Instagram, YouTube Shorts и Telegram по предметным запросам"},
            {"key": "matching", "title": "Сравнение", "detail": "Семантический Fit и ближайший референс"},
            {"key": "offers", "title": "Офферы", "detail": "Персональные сообщения для ручного согласования"},
        ],
    }
