"""Replaceable provider factories used by the discovery use case."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from ..infrastructure.providers import ApifySearchProvider
from ..infrastructure.telegram import TelegramProvider
from ..infrastructure.youtube import YouTubeProvider
from ..ports.contracts import ExternalDiscoveryPort, InstagramSearchPort


@dataclass(frozen=True)
class DiscoveryFactories:
    instagram_search: Callable[[str], InstagramSearchPort] = ApifySearchProvider
    youtube: Callable[..., ExternalDiscoveryPort] = YouTubeProvider
    telegram: Callable[..., ExternalDiscoveryPort] = TelegramProvider
