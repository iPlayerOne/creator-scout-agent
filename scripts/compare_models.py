#!/usr/bin/env python3
"""Run two model configurations against the same saved public profiles."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from creator_scout.benchmark.comparison import compare_arms, load_arm, markdown_report


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Cached A/B model comparison without discovery providers")
    parser.add_argument("--source-run", required=True, help="Run directory whose raw candidate pool is reused")
    parser.add_argument("--cache-dir", default="output/web-cache")
    parser.add_argument("--output-dir", default="output/model-comparison")
    parser.add_argument("--baseline-profile", default="gpt-4.1-mini")
    parser.add_argument("--baseline-judge", default="gpt-5.6-terra")
    parser.add_argument("--baseline-copy", default="gpt-5.6-terra")
    parser.add_argument("--challenger-profile", default="gpt-5.6-luna")
    parser.add_argument("--challenger-judge", default="gpt-5.6-luna")
    parser.add_argument("--challenger-copy", default="gpt-5.6-luna")
    parser.add_argument("--no-vision", action="store_true")
    return parser.parse_args()


def _prepare_cache(source_run: Path, source_cache: Path, experiment_cache: Path) -> tuple[int, list[str]]:
    if experiment_cache.exists():
        shutil.rmtree(experiment_cache)
    experiment_cache.mkdir(parents=True)
    for name in ("seed_profiles.json", "reference_analysis.json"):
        source = source_cache / name
        if source.is_file():
            shutil.copy2(source, experiment_cache / name)
    for name in ("profile_cards", "contact_sheets", "llm_responses"):
        source = source_cache / name
        if source.is_dir():
            shutil.copytree(source, experiment_cache / name)

    records = json.loads((source_run / "candidate_cards.json").read_text(encoding="utf-8"))
    profiles = [record["profile"] for record in records if isinstance(record, dict) and isinstance(record.get("profile"), dict)]
    unique = {}
    for profile in profiles:
        identity = f"{profile.get('platform', 'instagram')}:{profile.get('external_id') or profile.get('username')}"
        unique[identity] = profile
    (experiment_cache / "candidate_profiles.json").write_text(
        json.dumps(list(unique.values()), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    seeds = json.loads((experiment_cache / "seed_profiles.json").read_text(encoding="utf-8"))
    seed_handles = [
        str(profile.get("username") or "").strip()
        for profile in seeds
        if isinstance(profile, dict) and str(profile.get("username") or "").strip()
    ]
    return len(unique), seed_handles


def _run_arm(
    name: str,
    models: tuple[str, str, str],
    root: Path,
    cache: Path,
    pool_size: int,
    seed_handles: list[str],
    no_vision: bool,
) -> Path:
    output = root / name
    command = [
        sys.executable, str(PROJECT_DIR / "main.py"), "--mode", "live",
        "--output-dir", str(output), "--cache-dir", str(cache),
        "--use-cached-seeds", "--reuse-cached-candidates",
        "--seed-handles", ",".join(seed_handles),
        "--candidate-limit", str(pool_size), "--benchmark-pool-size", str(pool_size),
        "--top", "5", "--min-results", "5", "--profile-model", models[0],
        "--judge-model", models[1], "--copy-model", models[2], "--verbose",
    ]
    if no_vision:
        command.append("--no-vision")
    print(f"\n[{name}] {' / '.join(models)}", flush=True)
    subprocess.run(command, cwd=PROJECT_DIR, env=os.environ.copy(), check=True)
    return output


def main() -> int:
    args = parse_args()
    source_run = (PROJECT_DIR / args.source_run).resolve()
    source_cache = (PROJECT_DIR / args.cache_dir).resolve()
    root = (PROJECT_DIR / args.output_dir).resolve()
    if not (source_run / "candidate_cards.json").is_file():
        raise SystemExit("source run has no candidate_cards.json")
    if not (source_cache / "seed_profiles.json").is_file():
        raise SystemExit("source cache has no seed_profiles.json")
    root.mkdir(parents=True, exist_ok=True)
    experiment_cache = root / "shared-cache"
    pool_size, seed_handles = _prepare_cache(source_run, source_cache, experiment_cache)
    if pool_size < 2:
        raise SystemExit("cached candidate pool is too small")

    baseline_dir = _run_arm(
        "baseline", (args.baseline_profile, args.baseline_judge, args.baseline_copy),
        root, experiment_cache, pool_size, seed_handles, args.no_vision,
    )
    challenger_dir = _run_arm(
        "challenger", (args.challenger_profile, args.challenger_judge, args.challenger_copy),
        root, experiment_cache, pool_size, seed_handles, args.no_vision,
    )
    comparison = compare_arms(load_arm(baseline_dir), load_arm(challenger_dir))
    (root / "comparison.json").write_text(json.dumps(comparison, ensure_ascii=False, indent=2), encoding="utf-8")
    (root / "comparison.md").write_text(markdown_report(comparison), encoding="utf-8")
    print(f"\nComparison: {root / 'comparison.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
