"""Structural ports for external profile and discovery providers."""

from __future__ import annotations

from typing import Any, Protocol

from ..core.domain import Profile


class ProfileProviderPort(Protocol):
    def profiles(
        self, handles: list[str],
    ) -> tuple[list[Profile], list[dict[str, str]]]: ...


class InstagramSearchPort(Protocol):
    def users(
        self,
        queries: list[str],
        limit: int,
        round_number: int,
        search_type: str = "user",
    ) -> tuple[list[dict[str, Any]], list[dict[str, str]]]: ...


class ExternalDiscoveryPort(Protocol):
    def discover(
        self,
        queries: list[str],
        *,
        limit_per_query: int,
        max_profiles: int,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, str]],
    ]: ...
