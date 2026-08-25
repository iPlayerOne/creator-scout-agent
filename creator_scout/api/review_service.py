"""Application service for results, human feedback and blinded evaluation."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..benchmark.comparison import build_experiment_pool, experiment_payload
from ..benchmark.feedback import VALID_REASONS, FeedbackRepository
from ..benchmark.service import (
    PRODUCT_FIT_LABELS,
    REJECT_REASONS,
    BenchmarkRepository,
    benchmark_summary,
    build_benchmark_pool,
    new_label,
)
from .contracts import BenchmarkLabelRequest, FeedbackRequest
from .result_projection import build_result_payload, feedback_metrics, read_csv_rows
from .settings import DashboardSettings


class ReviewService:
    def __init__(
        self,
        settings: DashboardSettings,
        feedback: FeedbackRepository,
        benchmark: BenchmarkRepository,
    ) -> None:
        self.settings = settings
        self.feedback = feedback
        self.benchmark = benchmark

    def run_directory(self, run_id: str) -> Path:
        if run_id == "showcase":
            return self.settings.showcase_dir
        if not re.fullmatch(r"[a-f0-9]{12}", run_id):
            raise HTTPException(400, "Некорректный идентификатор запуска.")
        output_dir = self.settings.web_runs_dir / run_id
        if not output_dir.is_dir():
            raise HTTPException(404, "Запуск не найден.")
        return output_dir

    def result(self, output_dir: Path, *, showcase: bool, run_id: str = "") -> dict[str, Any]:
        return build_result_payload(
            output_dir,
            showcase=showcase,
            run_id=run_id,
            feedback=self.feedback,
            config=self.settings.projection,
        )

    def showcase(self) -> dict[str, Any]:
        return self.result(self.settings.showcase_dir, showcase=True)

    def latest_model_comparison(self) -> dict[str, Any]:
        report = self.latest_model_comparison_directory() / "comparison.json"
        try:
            payload = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise HTTPException(500, "Отчёт сравнения повреждён.") from error
        return payload

    def latest_model_comparison_directory(self) -> Path:
        root = self.settings.project_dir / "output" / "model-comparison"
        reports = sorted(
            root.glob("*/comparison.json") if root.is_dir() else [],
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        if not reports:
            raise HTTPException(404, "Сравнений моделей пока нет.")
        return reports[0].parent

    def model_comparison_benchmark(self, annotator_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,64}", annotator_id):
            raise HTTPException(400, "Некорректный идентификатор оценщика.")

        def image_url(item: dict[str, Any]) -> str:
            image_key = str(item.get("image_key") or "")
            if image_key and (self.settings.web_cache_dir / "contact_sheets" / f"{image_key}.jpg").is_file():
                return f"/api/model-comparison/media/{image_key}"
            return next(
                (
                    str(post.get("thumbnail_url") or "")
                    for post in item.get("posts", [])
                    if isinstance(post, dict) and str(post.get("thumbnail_url") or "").startswith("https://")
                ),
                "",
            )

        return experiment_payload(
            self.latest_model_comparison_directory(),
            self.benchmark,
            annotator_id,
            image_url=image_url,
        )

    def save_model_comparison_label(self, payload: BenchmarkLabelRequest) -> dict[str, Any]:
        if payload.product_fit not in PRODUCT_FIT_LABELS or payload.reject_reason not in REJECT_REASONS:
            raise HTTPException(400, "Некорректная benchmark-разметка.")
        root = self.latest_model_comparison_directory()
        pool = build_experiment_pool(root)
        if payload.run_id != pool["experiment_id"] or payload.dataset_version != pool["dataset_version"]:
            raise HTTPException(409, "A/B-набор изменился; обновите страницу.")
        if payload.item_id not in {item["item_id"] for item in pool["items"]}:
            raise HTTPException(404, "Карточка отсутствует в A/B-наборе.")
        self.benchmark.save(new_label(**payload.model_dump()))
        return self.model_comparison_benchmark(payload.annotator_id)

    def feedback_summary(self, run_id: str) -> dict[str, Any]:
        return feedback_metrics(run_id, self.run_directory(run_id), self.feedback)

    def _candidate(self, run_id: str, profile_url: str) -> tuple[dict[str, str], int]:
        normalized_url = profile_url.strip().rstrip("/")
        rows = read_csv_rows(self.run_directory(run_id) / "results.csv")
        for rank, row in enumerate(rows, start=1):
            if row.get("profile_url", "").strip().rstrip("/") == normalized_url:
                return row, rank
        raise HTTPException(404, "Кандидат не найден в результатах этого запуска.")

    def save_feedback(self, payload: FeedbackRequest) -> dict[str, Any]:
        if payload.reason_code not in VALID_REASONS:
            raise HTTPException(400, "Некорректная причина решения.")
        if payload.decision == "approved" and payload.reason_code != "good_fit":
            raise HTTPException(400, "Для одобрения используйте причину good_fit.")
        candidate, rank = self._candidate(payload.run_id, payload.profile_url)
        item = self.feedback.save(
            run_id=payload.run_id,
            profile_url=candidate.get("profile_url", ""),
            handle=candidate.get("handle", ""),
            decision=payload.decision,
            reason_code=payload.reason_code,
            note=payload.note,
            rank=rank,
            fit_score=float(candidate.get("fit_score") or 0),
        )
        return {"feedback": item.__dict__, "summary": self.feedback_summary(payload.run_id)}

    def benchmark_payload(self, run_id: str, annotator_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,64}", annotator_id):
            raise HTTPException(400, "Некорректный идентификатор оценщика.")
        pool = build_benchmark_pool(self.run_directory(run_id))
        labels = self.benchmark.labels(run_id, pool["dataset_version"])
        own_labels = {
            item["item_id"]: item
            for item in labels
            if item["annotator_id"] == annotator_id
        }
        public_items = [self._public_benchmark_item(run_id, item, own_labels) for item in pool["items"]]
        summary = benchmark_summary(pool, labels)
        own_summary = summary["annotators"].get(annotator_id, {
            "labelled": 0,
            "total": len(public_items),
            "coverage": 0.0,
            "complete": False,
        })
        return {
            "run_id": run_id,
            "dataset_version": pool["dataset_version"],
            "annotator_id": annotator_id,
            "items": public_items,
            "progress": own_summary,
            "summary": summary if own_summary.get("complete") else None,
            "blind": True,
        }

    def _public_benchmark_item(
        self,
        run_id: str,
        item: dict[str, Any],
        own_labels: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        handle = item["handle"].lstrip("@")
        image_key = item.get("image_key") or handle
        image_path = self.settings.web_cache_dir / "contact_sheets" / f"{image_key}.jpg"
        showcase_path = self.settings.web_dir / "assets" / "candidates" / f"{handle}.jpg"
        image_url = (
            f"/api/runs/{run_id}/media/{image_key}"
            if run_id != "showcase" and image_path.exists()
            else f"/assets/candidates/{handle}.jpg" if showcase_path.exists()
            else next(
                (
                    str(post.get("thumbnail_url") or "")
                    for post in item.get("posts", [])
                    if isinstance(post, dict) and str(post.get("thumbnail_url") or "").startswith("https://")
                ),
                "",
            )
        )
        private_fields = {
            "source_group", "fit_score", "model_rank", "model_selected", "model_rejection_reason",
        }
        return {
            key: value for key, value in item.items() if key not in private_fields
        } | {"image_url": image_url, "label": own_labels.get(item["item_id"])}

    def save_benchmark_label(self, payload: BenchmarkLabelRequest) -> dict[str, Any]:
        if payload.product_fit not in PRODUCT_FIT_LABELS or payload.reject_reason not in REJECT_REASONS:
            raise HTTPException(400, "Некорректная benchmark-разметка.")
        pool = build_benchmark_pool(self.run_directory(payload.run_id))
        if payload.dataset_version != pool["dataset_version"]:
            raise HTTPException(409, "Набор кандидатов изменился; обновите страницу разметки.")
        if payload.item_id not in {item["item_id"] for item in pool["items"]}:
            raise HTTPException(404, "Карточка отсутствует в benchmark-наборе.")
        self.benchmark.save(new_label(**payload.model_dump()))
        return self.benchmark_payload(payload.run_id, payload.annotator_id)
