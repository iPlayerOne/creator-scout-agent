#!/usr/bin/env python3
"""ASGI entry point; application wiring lives in creator_scout.api."""

from creator_scout.api.factory import app, context

__all__ = ["app", "context"]
