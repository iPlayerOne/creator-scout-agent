"""Per-run provider usage accounting without enforcing a spending limit."""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

PRICING_VERSION = "2026-08-23"

# Standard API prices in USD per one million tokens. Keeping this table local
# makes historical run estimates reproducible even when provider prices change.
OPENAI_PRICES_USD_PER_MTOK: dict[str, tuple[float, float, float]] = {
    "gpt-5.6-sol": (4.00, 0.40, 20.00),
    "gpt-5.6-terra": (2.00, 0.20, 12.00),
    "gpt-5.6-luna": (0.20, 0.02, 1.20),
    "gpt-4.1": (2.00, 0.50, 8.00),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4.1-nano": (0.10, 0.025, 0.40),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
}

# Free-tier pay-per-event prices returned by the actors used in this project.
APIFY_RESULT_PRICE_USD: dict[str, float] = {
    "apify~instagram-profile-scraper": 0.0026,
    "apify~instagram-search-scraper": 0.0027,
}


def _attribute(value: Any, name: str, default: Any = 0) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


def _model_price(model: str) -> tuple[float, float, float] | None:
    if model in OPENAI_PRICES_USD_PER_MTOK:
        return OPENAI_PRICES_USD_PER_MTOK[model]
    for prefix, price in OPENAI_PRICES_USD_PER_MTOK.items():
        if model.startswith(f"{prefix}-"):
            return price
    return None


class UsageLedger:
    """Thread-safe request ledger shared by all adapters in a pipeline run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[dict[str, Any]] = []

    def record_openai_success(self, *, model: str, operation: str, response: Any) -> None:
        usage = _attribute(response, "usage", {}) or {}
        input_tokens = int(_attribute(usage, "input_tokens", 0) or 0)
        output_tokens = int(_attribute(usage, "output_tokens", 0) or 0)
        input_details = _attribute(usage, "input_tokens_details", {}) or {}
        cached_input_tokens = min(
            input_tokens,
            int(_attribute(input_details, "cached_tokens", 0) or 0),
        )
        price = _model_price(model)
        cost = None
        if price:
            input_price, cached_price, output_price = price
            uncached_input_tokens = max(0, input_tokens - cached_input_tokens)
            cost = (
                uncached_input_tokens * input_price + cached_input_tokens * cached_price + output_tokens * output_price
            ) / 1_000_000
        self._append(
            {
                "provider": "OpenAI",
                "resource": model,
                "operation": operation,
                "status": "succeeded",
                "input_tokens": input_tokens,
                "cached_input_tokens": cached_input_tokens,
                "output_tokens": output_tokens,
                "results": 0,
                "cost_usd": cost,
                "cost_estimated": True,
            }
        )

    def record_openai_failure(self, *, model: str, operation: str) -> None:
        self._append(
            {
                "provider": "OpenAI",
                "resource": model,
                "operation": operation,
                "status": "failed",
                "input_tokens": 0,
                "cached_input_tokens": 0,
                "output_tokens": 0,
                "results": 0,
                "cost_usd": 0.0,
                "cost_estimated": True,
            }
        )

    def record_apify(
        self,
        *,
        actor_id: str,
        operation: str,
        status: str,
        result_count: int,
        provider_cost_usd: float | None,
    ) -> None:
        normalized_actor = actor_id.replace("/", "~")
        cost = provider_cost_usd
        estimated = False
        if cost is None:
            unit_price = APIFY_RESULT_PRICE_USD.get(normalized_actor)
            cost = result_count * unit_price if unit_price is not None else None
            estimated = True
        self._append(
            {
                "provider": "Apify",
                "resource": normalized_actor.replace("~", "/"),
                "operation": operation,
                "status": status,
                "input_tokens": 0,
                "cached_input_tokens": 0,
                "output_tokens": 0,
                "results": result_count,
                "cost_usd": cost,
                "cost_estimated": estimated,
            }
        )

    def _append(self, event: dict[str, Any]) -> None:
        with self._lock:
            self._events.append(event)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            events = [dict(event) for event in self._events]
        groups: dict[tuple[str, str, str], dict[str, Any]] = defaultdict(dict)
        for event in events:
            key = (event["provider"], event["resource"], event["operation"])
            row = groups[key]
            if not row:
                row.update(
                    {
                        "provider": event["provider"],
                        "resource": event["resource"],
                        "operation": event["operation"],
                        "requests": 0,
                        "successful_requests": 0,
                        "failed_requests": 0,
                        "input_tokens": 0,
                        "cached_input_tokens": 0,
                        "output_tokens": 0,
                        "results": 0,
                        "estimated_usd": 0.0,
                        "cost_complete": True,
                        "has_estimates": False,
                    }
                )
            row["requests"] += 1
            if event["status"] == "succeeded":
                row["successful_requests"] += 1
            else:
                row["failed_requests"] += 1
            for field in ("input_tokens", "cached_input_tokens", "output_tokens", "results"):
                row[field] += int(event[field])
            if event["cost_usd"] is None:
                row["cost_complete"] = False
            else:
                row["estimated_usd"] += float(event["cost_usd"])
            row["has_estimates"] = row["has_estimates"] or bool(event["cost_estimated"])

        rows = sorted(groups.values(), key=lambda row: (row["provider"], row["resource"], row["operation"]))
        for row in rows:
            row["estimated_usd"] = round(row["estimated_usd"], 8)
        totals = {
            "requests": sum(row["requests"] for row in rows),
            "successful_requests": sum(row["successful_requests"] for row in rows),
            "failed_requests": sum(row["failed_requests"] for row in rows),
            "input_tokens": sum(row["input_tokens"] for row in rows),
            "cached_input_tokens": sum(row["cached_input_tokens"] for row in rows),
            "output_tokens": sum(row["output_tokens"] for row in rows),
            "results": sum(row["results"] for row in rows),
            "estimated_usd": round(sum(row["estimated_usd"] for row in rows), 8),
            "cost_complete": all(row["cost_complete"] for row in rows),
        }
        return {
            "pricing_version": PRICING_VERSION,
            "currency": "USD",
            "totals": totals,
            "rows": rows,
            "note": (
                "OpenAI cost is calculated from response.usage and versioned token prices; "
                "Apify cost uses provider-reported run cost when available."
            ),
        }
