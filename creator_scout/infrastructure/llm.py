"""OpenAI transport adapter used by domain-facing analysis services."""

from __future__ import annotations

import json
import sys
from typing import Any

from ..core.config import ScoutSettings


class LLMGateway:
    """Keep SDK details, retries and request shapes out of business services."""

    def __init__(self, settings: ScoutSettings) -> None:
        self.settings = settings
        self.default_model = settings.profile_model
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
        content: list[dict[str, Any]] = [{"type": "input_text", "text": user}]
        for url in (image_urls or [])[:4]:
            content.append({"type": "input_image", "image_url": url, "detail": "low"})
        selected_model = model or self.default_model
        for attempt_model in dict.fromkeys([selected_model, self.default_model]):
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
                response = self.client.responses.create(**request)
                return json.loads(response.output_text.strip())
            except Exception as error:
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
                response = self.client.responses.create(**request)
                value = response.output_text.strip()
                if value:
                    return value
            except Exception as error:
                print(
                    f"[warn] Text generation failed for {attempt_model}: {error}",
                    file=sys.stderr,
                )
        return None
