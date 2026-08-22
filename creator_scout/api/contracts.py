"""Validated HTTP request contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class RunRequest(BaseModel):
    source_type: str = Field(pattern="^(default|sheet|handles)$")
    sheet_url: str = ""
    handles: list[str] = Field(default_factory=list, max_length=100)
    target_languages: str = Field(default="ru", max_length=40)
    target_geography: str = Field(default="Russia, Kazakhstan, Belarus", max_length=120)
    benchmark_mode: bool = False


class FeedbackRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    profile_url: str = Field(min_length=10, max_length=500)
    decision: Literal["approved", "rejected"]
    reason_code: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


class BenchmarkLabelRequest(BaseModel):
    run_id: str = Field(min_length=1, max_length=64)
    dataset_version: str = Field(pattern=r"^[a-f0-9]{16}$")
    item_id: str = Field(pattern=r"^[a-f0-9]{16}$")
    annotator_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{2,64}$")
    relevance: int = Field(ge=0, le=3)
    visual_fit: int = Field(ge=0, le=4)
    content_fit: int = Field(ge=0, le=4)
    audience_fit: int = Field(ge=0, le=4)
    product_fit: str
    reject_reason: str
    note: str = Field(default="", max_length=500)
