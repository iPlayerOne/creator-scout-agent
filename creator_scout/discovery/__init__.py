"""Cross-platform candidate discovery use cases."""

from .factories import DiscoveryFactories
from .policy import benchmark_pool_target, cached_candidate_priority, needs_more_candidates, product_search_queries
from .service import discover_candidates

__all__ = [
    "DiscoveryFactories",
    "benchmark_pool_target",
    "cached_candidate_priority",
    "discover_candidates",
    "needs_more_candidates",
    "product_search_queries",
]
