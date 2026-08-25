"""Stable, public-safe failure classification for runs."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ..infrastructure.llm import LLMUnavailableError
from ..infrastructure.runtime import HTTPJSONError


class FailureCategory(StrEnum):
    VALIDATION = "validation"
    PROVIDER_QUOTA = "provider_quota"
    PROVIDER_TRANSIENT = "provider_transient"
    PROVIDER_PERMANENT = "provider_permanent"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


@dataclass(frozen=True)
class RunFailure:
    code: str
    category: FailureCategory
    message: str
    retryable: bool


def classify_exception(error: Exception) -> RunFailure:
    message = " ".join(str(error).split())[:500] or "Неизвестная ошибка"
    lowered = message.casefold()
    if isinstance(error, TimeoutError):
        return RunFailure("run_timeout", FailureCategory.TIMEOUT, message, True)
    if isinstance(error, HTTPJSONError):
        if error.code == 429 or error.code >= 500:
            return RunFailure("provider_unavailable", FailureCategory.PROVIDER_TRANSIENT, message, True)
        if error.code in {401, 403}:
            return RunFailure("provider_access_denied", FailureCategory.PROVIDER_QUOTA, message, False)
        return RunFailure("provider_request_failed", FailureCategory.PROVIDER_PERMANENT, message, False)
    if isinstance(error, LLMUnavailableError):
        return RunFailure("llm_unavailable", FailureCategory.PROVIDER_QUOTA, message, False)
    if any(marker in lowered for marker in ("quota", "limit exceeded", "not enough", "billing")):
        return RunFailure("provider_quota_exceeded", FailureCategory.PROVIDER_QUOTA, message, False)
    if any(marker in lowered for marker in ("http 429", "http 500", "http 502", "http 503", "http 504")):
        return RunFailure("provider_unavailable", FailureCategory.PROVIDER_TRANSIENT, message, True)
    if any(marker in lowered for marker in ("нужно минимум", "provide --", "не настроен", "кэш референсов пуст")):
        return RunFailure("invalid_run_input", FailureCategory.VALIDATION, message, False)
    return RunFailure("run_failed", FailureCategory.INTERNAL, message, False)
