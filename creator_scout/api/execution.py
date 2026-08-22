"""Background process adapter used by the web dashboard."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from ..runs.jobs import JobRepository


@dataclass(frozen=True)
class DashboardRunConfig:
    project_dir: Path
    web_runs_dir: Path
    web_cache_dir: Path
    max_seeds: int
    max_run_seconds: int
    candidate_limit: int
    search_rounds: int
    min_results: int
    enabled_platforms: str
    fresh_runs: bool
    use_cached_seeds: bool
    reuse_cached_candidates: bool
    benchmark_pool_size: int


def progress_stage(line: str) -> tuple[str, str] | None:
    mapping = [
        ("читаю исходную", "input"),
        ("получаю", "enrichment"),
        ("дополучаю", "enrichment"),
        ("анализирую", "enrichment"),
        ("динамически", "curation"),
        ("собираю портрет", "portrait"),
        ("поиск", "discovery"),
        ("оцениваю", "matching"),
        ("пишу оффер", "offers"),
        ("записываю", "export"),
    ]
    lowered = line.casefold()
    for marker, stage in mapping:
        if marker in lowered:
            return stage, line.replace("[progress]", "").strip()
    return None


class DashboardRunExecutor:
    """Build and supervise one bounded CLI process; persistence stays in JobRepository."""

    def __init__(
        self,
        config: DashboardRunConfig,
        repository: JobRepository,
        result_builder: Callable[[Path, str], dict[str, Any]],
    ):
        self.config = config
        self.repository = repository
        self.result_builder = result_builder

    def build_command(
        self,
        job_id: str,
        payload: Any,
        handles: list[str],
        sheet_url: str,
    ) -> list[str]:
        config = self.config
        output_dir = config.web_runs_dir / job_id
        command = [
            sys.executable, str(config.project_dir / "main.py"),
            "--mode", "live",
            "--output-dir", str(output_dir),
            "--cache-dir", str(config.web_cache_dir),
            "--seed-limit", "0" if payload.source_type == "default" else str(config.max_seeds),
            "--candidate-limit", str(config.candidate_limit),
            "--search-limit", "5",
            "--search-rounds", str(config.search_rounds),
            "--queries-per-round", "3",
            "--min-results", str(config.min_results),
            "--platforms", config.enabled_platforms,
            "--target-languages", payload.target_languages,
            "--target-geography", payload.target_geography,
            "--verbose",
        ]
        if config.fresh_runs:
            command.append("--fresh")
        if config.use_cached_seeds:
            command.append("--use-cached-seeds")
        if config.reuse_cached_candidates:
            command.append("--reuse-cached-candidates")
        if payload.benchmark_mode:
            command.extend([
                "--benchmark-pool-size",
                str(min(config.candidate_limit, config.benchmark_pool_size)),
            ])

        cached_seed_handles: list[str] = []
        cached_seed_path = config.web_cache_dir / "seed_profiles.json"
        if config.use_cached_seeds and not handles and cached_seed_path.exists():
            try:
                cached_seed_handles = [
                    str(item.get("username", "")).strip()
                    for item in json.loads(cached_seed_path.read_text(encoding="utf-8"))
                    if isinstance(item, dict) and str(item.get("username", "")).strip()
                ]
            except (json.JSONDecodeError, OSError):
                cached_seed_handles = []
        if handles:
            command.extend(["--seed-handles", ",".join(handles)])
        elif cached_seed_handles:
            command.extend(["--seed-handles", ",".join(cached_seed_handles)])
        else:
            command.extend(["--sheet-url", sheet_url])
        return command

    def execute(self, job_id: str, request_payload: Any, handles: list[str], sheet_url: str) -> None:
        output_dir = self.config.web_runs_dir / job_id
        command = self.build_command(job_id, request_payload, handles, sheet_url)
        self.repository.update(job_id, status="running", stage="input", message="Проверяем исходную базу")
        started = time.monotonic()
        last_error = ""
        try:
            process = subprocess.Popen(
                command,
                cwd=self.config.project_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env=os.environ.copy(),
            )
            assert process.stdout is not None
            for line in process.stdout:
                clean_line = line.strip()
                if not clean_line:
                    continue
                if clean_line.startswith("ERROR:"):
                    last_error = clean_line.removeprefix("ERROR:").strip()
                self.repository.append_log(job_id, clean_line)
                update = progress_stage(clean_line)
                if update:
                    self.repository.update(job_id, stage=update[0], message=update[1])
                if time.monotonic() - started > self.config.max_run_seconds:
                    process.terminate()
                    raise TimeoutError("Запуск превысил допустимое время.")
            if process.wait() != 0:
                raise RuntimeError(
                    last_error
                    or "Агент завершил запуск с ошибкой. Подробности сохранены в журнале."
                )
            result = self.result_builder(output_dir, job_id)
            self.repository.update(
                job_id,
                status="completed",
                stage="completed",
                message=f"Готово: {len(result['candidates'])} финалистов",
                result=result,
            )
        except Exception as error:
            self.repository.update(job_id, status="failed", stage="failed", message=str(error))
