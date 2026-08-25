"""Explicit dependency graph for the dashboard application."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from fastapi import Request

from ..benchmark.feedback import FeedbackRepository
from ..benchmark.service import BenchmarkRepository
from ..runs.jobs import JobRepository
from .execution import DashboardRunConfig, DashboardRunExecutor
from .review_service import ReviewService
from .run_service import RunService
from .settings import DashboardSettings


@dataclass(frozen=True)
class ApiContext:
    settings: DashboardSettings
    review: ReviewService
    runs: RunService


def build_context(project_dir: Path) -> ApiContext:
    settings = DashboardSettings.from_environment(project_dir)
    feedback = FeedbackRepository(settings.feedback_db)
    benchmark = BenchmarkRepository(settings.benchmark_db)
    jobs = JobRepository(settings.job_db)
    jobs.mark_active_interrupted()
    review = ReviewService(settings, feedback, benchmark)
    runner = DashboardRunExecutor(
        DashboardRunConfig(
            project_dir=settings.project_dir,
            web_runs_dir=settings.web_runs_dir,
            web_cache_dir=settings.web_cache_dir,
            max_seeds=settings.max_seeds,
            max_run_seconds=settings.max_run_seconds,
            candidate_limit=settings.candidate_limit,
            search_rounds=settings.search_rounds,
            queries_per_round=settings.queries_per_round,
            min_results=settings.min_results,
            enabled_platforms=settings.enabled_platforms,
            fresh_runs=settings.fresh_runs,
            use_cached_seeds=settings.use_cached_seeds,
            reuse_cached_candidates=settings.reuse_cached_candidates,
            benchmark_pool_size=settings.benchmark_pool_size,
        ),
        jobs,
        lambda output_dir, run_id: review.result(output_dir, showcase=False, run_id=run_id),
    )
    runs = RunService(
        settings,
        jobs,
        runner,
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="creator-scout-dashboard"),
    )
    return ApiContext(settings=settings, review=review, runs=runs)


def context_from(request: Request) -> ApiContext:
    return request.app.state.context
