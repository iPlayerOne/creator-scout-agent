"""Pipeline orchestration, run state and immutable artifacts.

The public pipeline facade is loaded lazily so lightweight contracts and
lifecycle modules do not pull in every provider and use case.
"""

from typing import Any

__all__ = ["PipelineDependencies", "run"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from .pipeline import PipelineDependencies, run

        return {"PipelineDependencies": PipelineDependencies, "run": run}[name]
    raise AttributeError(name)
