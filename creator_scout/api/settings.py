"""Dashboard configuration resolved once at the composition root."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .result_projection import DashboardProjectionConfig


@dataclass(frozen=True)
class DashboardSettings:
    project_dir: Path
    web_dir: Path
    showcase_dir: Path
    web_runs_dir: Path
    web_cache_dir: Path
    feedback_db: Path
    benchmark_db: Path
    job_db: Path
    max_seeds: int
    max_run_seconds: int
    rate_limit_seconds: int
    access_code: str
    allow_unprotected: bool
    fresh_runs: bool
    enabled_platforms: str
    use_cached_seeds: bool
    reuse_cached_candidates: bool
    candidate_limit: int
    search_rounds: int
    queries_per_round: int
    min_results: int
    benchmark_pool_size: int
    app_name: str
    app_description: str
    default_source_label: str
    default_sheet_url: str
    redact_brand: bool
    campaign_brand_name: str
    public_brand_label: str

    @classmethod
    def from_environment(cls, project_dir: Path) -> "DashboardSettings":
        web_dir = project_dir / "web"
        web_runs_dir = project_dir / "output" / "web-runs"
        web_cache_dir = Path(
            os.getenv("DASHBOARD_CACHE_DIR", str(project_dir / "output" / "web-cache"))
        ).expanduser()
        if not web_cache_dir.is_absolute():
            web_cache_dir = project_dir / web_cache_dir
        web_runs_dir.mkdir(parents=True, exist_ok=True)
        web_cache_dir.mkdir(parents=True, exist_ok=True)
        return cls(
            project_dir=project_dir,
            web_dir=web_dir,
            showcase_dir=project_dir / "output" / "final-auto",
            web_runs_dir=web_runs_dir,
            web_cache_dir=web_cache_dir,
            feedback_db=Path(os.getenv("FEEDBACK_DB_PATH", str(project_dir / "output" / "feedback.sqlite3"))),
            benchmark_db=Path(os.getenv("BENCHMARK_DB_PATH", str(project_dir / "output" / "benchmark.sqlite3"))),
            job_db=Path(os.getenv("JOB_DB_PATH", str(project_dir / "output" / "jobs.sqlite3"))),
            max_seeds=int(os.getenv("DASHBOARD_MAX_SEEDS", "10")),
            max_run_seconds=int(os.getenv("DASHBOARD_MAX_RUN_SECONDS", "900")),
            rate_limit_seconds=int(os.getenv("DASHBOARD_RATE_LIMIT_SECONDS", "60")),
            access_code=os.getenv("DASHBOARD_ACCESS_CODE", ""),
            allow_unprotected=os.getenv("DASHBOARD_ALLOW_UNPROTECTED_RUNS", "0") == "1",
            fresh_runs=os.getenv("DASHBOARD_FRESH_RUNS", "0") == "1",
            enabled_platforms=os.getenv("ENABLED_PLATFORMS", "instagram"),
            use_cached_seeds=os.getenv("DASHBOARD_USE_CACHED_SEEDS", "0") == "1",
            reuse_cached_candidates=os.getenv("DASHBOARD_REUSE_CACHED_CANDIDATES", "0") == "1",
            candidate_limit=int(os.getenv("DASHBOARD_CANDIDATE_LIMIT", "25")),
            search_rounds=int(os.getenv("DASHBOARD_SEARCH_ROUNDS", "4")),
            queries_per_round=max(1, min(3, int(os.getenv("DASHBOARD_QUERIES_PER_ROUND", "1")))),
            min_results=int(os.getenv("DASHBOARD_MIN_RESULTS", "5")),
            benchmark_pool_size=int(os.getenv("DASHBOARD_BENCHMARK_POOL_SIZE", "20")),
            app_name=os.getenv("DASHBOARD_NAME", "Creator Scout").strip() or "Creator Scout",
            app_description=os.getenv(
                "DASHBOARD_DESCRIPTION",
                "Анализ референсной базы и поиск похожих авторов",
            ).strip(),
            default_source_label=os.getenv(
                "DASHBOARD_SOURCE_LABEL", "Google Sheets · референсная база",
            ).strip(),
            default_sheet_url=os.getenv("DEFAULT_SHEET_URL", "").strip(),
            redact_brand=os.getenv("DASHBOARD_REDACT_BRAND", "1") == "1",
            campaign_brand_name=os.getenv("BRAND_NAME", "Demo Fashion Brand").strip(),
            public_brand_label=os.getenv("DASHBOARD_PUBLIC_BRAND_LABEL", "бренд").strip() or "бренд",
        )

    @property
    def projection(self) -> DashboardProjectionConfig:
        return DashboardProjectionConfig(
            web_dir=self.web_dir,
            web_cache_dir=self.web_cache_dir,
            redact_brand=self.redact_brand,
            campaign_brand_name=self.campaign_brand_name,
            public_brand_label=self.public_brand_label,
        )
