#!/usr/bin/env python3
"""Evaluate a completed output directory and fail on critical regressions."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

from creator_scout.runs.evaluation import evaluate_run  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate creator-scout output")
    parser.add_argument("--output-dir", default="output/latest")
    parser.add_argument("--min-candidates", type=int, default=3)
    parser.add_argument("--max-candidates", type=int, default=5)
    args = parser.parse_args()
    output_dir = Path(args.output_dir)
    report = evaluate_run(output_dir, min_candidates=args.min_candidates, max_candidates=args.max_candidates)
    report_path = output_dir / "evaluation.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Evaluation: {report['overall_score']} / 100")
    print(f"Checks: {report['passed_checks']} / {report['total_checks']}")
    if report["critical_failures"]:
        print("Critical failures:")
        for failure in report["critical_failures"]:
            print(f"- {failure}")
    print(f"Report: {report_path.resolve()}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
