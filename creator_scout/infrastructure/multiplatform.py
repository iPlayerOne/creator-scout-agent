"""Backward-compatible imports for external platform adapters.

New code should import from ``infrastructure.youtube`` or
``infrastructure.telegram`` directly.
"""

from .telegram import TelegramProvider, telegram_reaction_count
from .youtube import YouTubeProvider, parse_iso8601_duration

__all__ = [
    "TelegramProvider",
    "YouTubeProvider",
    "parse_iso8601_duration",
    "telegram_reaction_count",
]
