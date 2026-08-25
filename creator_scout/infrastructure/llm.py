"""OpenAI transport adapter used by domain-facing analysis services."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from typing import Any

from ..core.config import ScoutSettings
from .cache import Cache
from .usage import UsageLedger


class LLMUnavailableError(RuntimeError):
    """The configured provider cannot serve requests until its setup changes."""


def _is_non_retryable_provider_error(error: Exception) -> bool:
    """Recognize account/configuration failures without depending on SDK classes."""
    status_code = getattr(error, "status_code", None)
    code = getattr(error, "code", None)
    body = getattr(error, "body", None)
    haystack = " ".join(str(value) for value in (code, body, error)).casefold()
    return status_code in {401, 403} or any(
        marker in haystack
        for marker in (
            "insufficient_quota",
            "invalid_api_key",
            "billing_hard_limit_reached",
            "billing_not_active",
        )
    )


class LLMGateway:
    """Keep SDK details, retries and request shapes out of business services."""

    def __init__(
        self,
        settings: ScoutSettings,
        usage: UsageLedger | None = None,
        cache: Cache | None = None,
    ) -> None:
        self.settings = settings
        self.default_model = settings.profile_model
        self.usage = usage or UsageLedger()
        self.cache = cache
        self._state_lock = threading.Lock()
        self._unavailable_reason: str | None = None
        self.client: Any | None = None
        if not settings.openai_api_key:
            return
        try:
            from openai import OpenAI  # type: ignore

            self.client = OpenAI(
                api_key=settings.openai_api_key,
                timeout=settings.openai_timeout_seconds,
                max_retries=1,
            )
        except ImportError:
            print(
                "[warn] openai package is not installed; using heuristic fallback",
                file=sys.stderr,
            )

    @staticmethod
    def _request_fingerprint(request: dict[str, Any], response_kind: str) -> str:
        encoded = json.dumps(
            {"version": 1, "response_kind": response_kind, "request": request},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _ensure_available(self) -> None:
        with self._state_lock:
            reason = self._unavailable_reason
        if reason:
            raise LLMUnavailableError(reason)

    def _open_circuit(self) -> None:
        reason = "OpenAI API недоступен: проверьте API-ключ и баланс аккаунта."
        with self._state_lock:
            self._unavailable_reason = reason
        raise LLMUnavailableError(reason)

    def json(
        self,
        system: str,
        user: str,
        schema_name: str,
        schema: dict[str, Any],
        image_urls: list[str] | None = None,
        model: str | None = None,
    ) -> dict[str, Any] | None:
        if not self.client:
            return None
        self._ensure_available()
        content: list[dict[str, Any]] = [{"type": "input_text", "text": user}]
        for url in (image_urls or [])[:4]:
            content.append({"type": "input_image", "image_url": url, "detail": "low"})
        selected_model = model or self.default_model
        for attempt_model in dict.fromkeys([selected_model, self.default_model]):
            request_recorded = False
            try:
                request: dict[str, Any] = {
                    "model": attempt_model,
                    "store": False,
                    "instructions": system,
                    "input": [{"role": "user", "content": content}],
                    "max_output_tokens": 2500,
                    "text": {
                        "format": {
                            "type": "json_schema",
                            "name": schema_name,
                            "strict": True,
                            "schema": schema,
                        },
                    },
                }
                if attempt_model.startswith("gpt-5.6"):
                    request["reasoning"] = {"effort": "low"}
                fingerprint = self._request_fingerprint(request, "json")
                cached = self.cache.load_llm_response(fingerprint) if self.cache else None
                if isinstance(cached, dict):
                    return cached
                response = self.client.responses.create(**request)
                self.usage.record_openai_success(
                    model=attempt_model,
                    operation=schema_name,
                    response=response,
                )
                request_recorded = True
                parsed = json.loads(response.output_text.strip())
                if self.cache:
                    self.cache.save_llm_response(fingerprint, parsed)
                return parsed
            except Exception as error:
                if not request_recorded:
                    self.usage.record_openai_failure(
                        model=attempt_model,
                        operation=schema_name,
                    )
                if _is_non_retryable_provider_error(error):
                    self._open_circuit()
                print(f"[warn] LLM call failed for {attempt_model}: {error}", file=sys.stderr)
        return None

    def text(
        self,
        *,
        system: str,
        user: str,
        models: list[str],
        max_output_tokens: int,
    ) -> str | None:
        if not self.client:
            return None
        self._ensure_available()
        for attempt_model in dict.fromkeys(models):
            try:
                request: dict[str, Any] = {
                    "model": attempt_model,
                    "store": False,
                    "instructions": system,
                    "input": user,
                    "max_output_tokens": max_output_tokens,
                }
                if attempt_model.startswith("gpt-5.6"):
                    request["reasoning"] = {"effort": "low"}
                fingerprint = self._request_fingerprint(request, "text")
                cached = self.cache.load_llm_response(fingerprint) if self.cache else None
                if isinstance(cached, str) and cached:
                    return cached
                response = self.client.responses.create(**request)
                self.usage.record_openai_success(
                    model=attempt_model,
                    operation="offer_draft",
                    response=response,
                )
                value = response.output_text.strip()
                if value:
                    if self.cache:
                        self.cache.save_llm_response(fingerprint, value)
                    return value
            except Exception as error:
                self.usage.record_openai_failure(
                    model=attempt_model,
                    operation="offer_draft",
                )
                if _is_non_retryable_provider_error(error):
                    self._open_circuit()
                print(
                    f"[warn] Text generation failed for {attempt_model}: {error}",
                    file=sys.stderr,
                )
        return None
