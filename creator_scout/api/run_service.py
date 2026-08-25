"""Application service for persistent, idempotent dashboard runs."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from typing import Any

from fastapi import HTTPException

from ..infrastructure.instagram import extract_handle, valid_instagram_handle
from ..runs.jobs import JobRepository
from ..runs.quality import finalist_completeness
from .contracts import RunRequest
from .execution import DashboardRunExecutor
from .settings import DashboardSettings


def request_hash(payload: RunRequest) -> str:
    encoded = json.dumps(
        payload.model_dump(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def public_job(job: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "id",
        "status",
        "stage",
        "message",
        "result",
        "log",
        "retry_of",
        "created_at",
        "updated_at",
        "error_code",
        "error_category",
        "retryable",
    }
    return {key: value for key, value in job.items() if key in fields}


def refresh_media_urls(job: dict[str, Any], settings: DashboardSettings) -> dict[str, Any]:
    """Hydrate media links from current artifacts, including recovered previews."""
    payload = deepcopy(public_job(job))
    result = payload.get("result")
    if not isinstance(result, dict):
        return payload
    job_id = str(payload.get("id", ""))
    for candidate in result.get("candidates", []):
        image_key = str(candidate.get("image_key") or "")
        if image_key and (settings.web_cache_dir / "contact_sheets" / f"{image_key}.jpg").is_file():
            candidate["image_url"] = f"/api/runs/{job_id}/media/{image_key}"
            candidate["media"] = {
                "url": candidate["image_url"], "status": "available",
                "source": "run_cache", "reason": "",
            }
        elif str(candidate.get("image_url") or "").startswith("https://"):
            candidate["media"] = {
                "url": candidate["image_url"], "status": "remote_only",
                "source": "provider_preview", "reason": "preview_not_cached",
            }
        else:
            candidate["media"] = {
                "url": "", "status": "unavailable",
                "source": "none", "reason": "no_public_media",
            }
        candidate["completeness"] = finalist_completeness(candidate)
    return payload


class RunService:
    def __init__(
        self,
        settings: DashboardSettings,
        jobs: JobRepository,
        runner: DashboardRunExecutor,
        executor: ThreadPoolExecutor,
    ) -> None:
        self.settings = settings
        self.jobs = jobs
        self.runner = runner
        self.executor = executor
        self.lock = threading.Lock()
        self.last_run_by_ip: dict[str, float] = {}

    def validate_request(self, payload: RunRequest) -> tuple[list[str], str]:
        if payload.source_type == "default":
            if not self.settings.default_sheet_url:
                raise HTTPException(400, "Источник по умолчанию не настроен. Задайте DEFAULT_SHEET_URL.")
            return [], self.settings.default_sheet_url
        if payload.source_type == "sheet":
            pattern = r"https://docs\.google\.com/spreadsheets/d/[A-Za-z0-9_-]+(?:/.*)?"
            if not re.fullmatch(pattern, payload.sheet_url.strip()):
                raise HTTPException(400, "Нужна ссылка на публичную Google Sheets.")
            return [], payload.sheet_url.strip()

        handles = []
        seen = set()
        for raw in payload.handles:
            handle = extract_handle(raw) or raw.strip().lstrip("@").lower()
            if not valid_instagram_handle(handle or ""):
                raise HTTPException(400, f"Не удалось распознать Instagram-профиль: {raw[:80]}")
            if handle not in seen:
                seen.add(handle)
                handles.append(handle)
        if len(handles) < 2:
            raise HTTPException(400, "Добавьте минимум два разных Instagram-профиля.")
        if len(handles) > self.settings.max_seeds:
            raise HTTPException(
                400,
                f"В одном тестовом запуске доступно не больше {self.settings.max_seeds} профилей.",
            )
        return handles, ""

    @staticmethod
    def _validate_idempotency_key(value: str | None) -> str | None:
        if value is None:
            return None
        key = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", key):
            raise HTTPException(400, "Idempotency-Key должен содержать 8–128 безопасных символов.")
        return key

    def start(
        self,
        payload: RunRequest,
        *,
        client_ip: str,
        idempotency_key: str | None,
    ) -> dict[str, Any]:
        handles, sheet_url = self.validate_request(payload)
        payload_hash = request_hash(payload)
        key = self._validate_idempotency_key(idempotency_key)
        if key:
            existing = self.jobs.by_idempotency_key(key)
            if existing:
                if existing["request_hash"] != payload_hash:
                    raise HTTPException(409, "Этот Idempotency-Key уже использован с другими параметрами.")
                return {"job_id": existing["id"], "reused": True}

        now = time.monotonic()
        with self.lock:
            if self.jobs.has_active():
                raise HTTPException(409, "Сейчас уже выполняется один запуск. Попробуйте немного позже.")
            previous_run = self.last_run_by_ip.get(client_ip)
            if previous_run is not None and now - previous_run < self.settings.rate_limit_seconds:
                raise HTTPException(429, "Слишком частые запуски. Подождите минуту.")
            self.last_run_by_ip[client_ip] = now
            job_id = uuid.uuid4().hex[:12]
            self.jobs.create(
                job_id=job_id,
                request=payload.model_dump(),
                request_hash=payload_hash,
                client_ip=client_ip,
                idempotency_key=key,
            )
        self.executor.submit(self.runner.execute, job_id, payload, handles, sheet_url)
        return {"job_id": job_id, "reused": False}

    def get(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if not job:
            raise HTTPException(404, "Запуск не найден.")
        return refresh_media_urls(job, self.settings)

    def latest(self) -> dict[str, Any]:
        jobs = self.jobs.recent_completed()
        if not jobs:
            raise HTTPException(404, "Завершённых запусков пока нет.")
        job = next(
            (
                item
                for item in jobs
                if item.get("result", {}).get("quality_gate", {}).get("status") != "degraded"
                and item.get("result", {}).get("portrait", {}).get("analysis_mode") == "llm"
                and bool(item.get("result", {}).get("candidates"))
                and all(
                    candidate.get("match_mode") == "llm_semantic"
                    for candidate in item.get("result", {}).get("candidates", [])
                )
            ),
            jobs[0],
        )
        return refresh_media_urls(job, self.settings)

    def retry(
        self,
        job_id: str,
        *,
        client_ip: str,
        idempotency_key: str | None,
    ) -> dict[str, Any]:
        original = self.jobs.get(job_id)
        if not original:
            raise HTTPException(404, "Запуск не найден.")
        if original["status"] not in {"failed", "interrupted"}:
            raise HTTPException(409, "Повторить можно только завершившийся с ошибкой или прерванный запуск.")
        if original.get("retryable") is False:
            raise HTTPException(
                409,
                "Эта ошибка не исправится повторным запуском: проверьте входные данные или лимиты провайдера.",
            )
        payload = RunRequest.model_validate(original["request"])
        handles, sheet_url = self.validate_request(payload)
        payload_hash = request_hash(payload)
        key = self._validate_idempotency_key(idempotency_key)
        if key:
            existing = self.jobs.by_idempotency_key(key)
            if existing:
                if existing["request_hash"] != payload_hash or existing["retry_of"] != job_id:
                    raise HTTPException(409, "Этот Idempotency-Key уже использован для другого запуска.")
                return {"job_id": existing["id"], "reused": True, "retry_of": job_id}
        with self.lock:
            if self.jobs.has_active():
                raise HTTPException(409, "Сейчас уже выполняется один запуск. Попробуйте немного позже.")
            retry_id = uuid.uuid4().hex[:12]
            self.jobs.create(
                job_id=retry_id,
                request=payload.model_dump(),
                request_hash=payload_hash,
                client_ip=client_ip,
                idempotency_key=key,
                retry_of=job_id,
            )
        self.executor.submit(self.runner.execute, retry_id, payload, handles, sheet_url)
        return {"job_id": retry_id, "reused": False, "retry_of": job_id}
