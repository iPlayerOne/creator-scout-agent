"""Read-only queries over completed pipeline artifacts.

The same functions are used by tests, CLI commands, and HTTP endpoints. Keeping
artifact inspection in the application avoids coupling the product to a
particular AI host or tool protocol.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from ..ranking.scoring import reproduce_score
from .evaluation import evaluate_run


class RunQueryError(ValueError):
    """Raised when a requested run or finalist cannot be inspected safely."""


def resolve_run_dir(project_dir: Path, run_dir: str) -> Path:
    """Resolve a run directory while preventing reads outside the project."""
    project_root = project_dir.resolve()
    requested = Path(run_dir)
    candidate = requested.resolve() if requested.is_absolute() else (project_root / requested).resolve()
    try:
        candidate.relative_to(project_root)
    except ValueError as error:
        raise RunQueryError("run_dir must stay inside the project directory") from error
    if not candidate.is_dir():
        raise RunQueryError(f"run directory does not exist: {run_dir}")
    return candidate


def _read_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise RunQueryError(f"required artifact is missing: {path.name}")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _jsonish(value: Any, default: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default


def _normalize_handle(handle: str) -> str:
    return handle.strip().casefold().lstrip("@")


def list_finalists(project_dir: Path, run_dir: str) -> dict[str, Any]:
    output_dir = resolve_run_dir(project_dir, run_dir)
    rows = _read_csv(output_dir / "results.csv")
    finalists = [
        {
            "handle": row.get("handle", ""),
            "platform": row.get("platform", "instagram"),
            "profile_url": row.get("profile_url", ""),
            "fit_score": row.get("fit_score", ""),
            "confidence": row.get("confidence", ""),
            "product_fit": row.get("product_fit", ""),
            "status": row.get("status", ""),
        }
        for row in rows
    ]
    return {
        "run_dir": str(output_dir.relative_to(project_dir.resolve())),
        "count": len(finalists),
        "finalists": finalists,
    }


def get_finalist(project_dir: Path, run_dir: str, handle: str) -> dict[str, Any]:
    output_dir = resolve_run_dir(project_dir, run_dir)
    wanted = _normalize_handle(handle)
    row = next(
        (item for item in _read_csv(output_dir / "results.csv") if _normalize_handle(item.get("handle", "")) == wanted),
        None,
    )
    if row is None:
        raise RunQueryError(f"finalist not found: {handle}")
    return {
        "run_dir": str(output_dir.relative_to(project_dir.resolve())),
        "handle": row.get("handle", ""),
        "platform": row.get("platform", "instagram"),
        "profile_url": row.get("profile_url", ""),
        "fit_score": row.get("fit_score", ""),
        "confidence": row.get("confidence", ""),
        "nearest_reference": row.get("nearest_reference", ""),
        "why_fits": row.get("why_fits", ""),
        "product_fit": row.get("product_fit", ""),
        "product_fit_reason": row.get("product_fit_reason", ""),
        "product_role": row.get("product_role", ""),
        "evidence_items": _jsonish(row.get("evidence_items", ""), []),
        "risks_and_checks": _jsonish(row.get("risks_and_checks", ""), []),
        "score_breakdown": _jsonish(row.get("score_breakdown", ""), {}),
        "status": row.get("status", ""),
    }


def verify_finalist_score(project_dir: Path, run_dir: str, handle: str) -> dict[str, Any]:
    finalist = get_finalist(project_dir, run_dir, handle)
    try:
        saved_score = float(finalist["fit_score"])
    except (TypeError, ValueError) as error:
        raise RunQueryError(f"invalid saved fit_score for {handle}") from error
    breakdown = finalist["score_breakdown"]
    if not isinstance(breakdown, dict) or not breakdown:
        raise RunQueryError(f"score breakdown is missing for {handle}")
    reproduced = reproduce_score(breakdown)
    difference = round(abs(saved_score - reproduced), 4)
    return {
        "handle": finalist["handle"],
        "saved_score": saved_score,
        "reproduced_score": reproduced,
        "difference": difference,
        "passed": difference <= 0.11,
    }


def evaluate_completed_run(project_dir: Path, run_dir: str) -> dict[str, Any]:
    output_dir = resolve_run_dir(project_dir, run_dir)
    return evaluate_run(output_dir)
