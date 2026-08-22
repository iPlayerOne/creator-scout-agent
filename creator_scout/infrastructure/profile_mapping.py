"""Mapping from provider-specific Instagram JSON to the domain model."""

from __future__ import annotations

import re
from typing import Any

from ..core.domain import Profile, coerce_int, listify
from .instagram import canonical_instagram_url


def profile_from_record(record: dict[str, Any], source: str) -> Profile | None:
    raw_username = record.get("username") or record.get("ownerUsername") or record.get("handle") or ""
    username = str(raw_username).lstrip("@").strip().lower()
    if not username:
        return None
    raw_posts = record.get("latestPosts") or record.get("latest_posts") or record.get("posts") or []
    related = record.get("relatedProfiles") or record.get("related_profiles") or []
    related_handles: list[str] = []
    for item in listify(related):
        candidate = item.get("username") if isinstance(item, dict) else item
        if candidate:
            candidate = str(candidate).lstrip("@").lower()
            if re.fullmatch(r"[a-z0-9._]+", candidate):
                related_handles.append(candidate)
    return Profile(
        username=username,
        url=record.get("url") or record.get("profileUrl") or canonical_instagram_url(username),
        full_name=str(record.get("fullName") or record.get("full_name") or ""),
        bio=str(record.get("biography") or record.get("bio") or ""),
        followers=coerce_int(record.get("followersCount") or record.get("followers")),
        following=coerce_int(record.get("followsCount") or record.get("following")),
        posts_count=coerce_int(record.get("postsCount") or record.get("posts_count")),
        latest_posts=[post for post in listify(raw_posts) if isinstance(post, dict)],
        related_handles=related_handles,
        is_private=bool(record.get("isPrivate") or record.get("private")),
        is_business=bool(record.get("isBusinessAccount") or record.get("is_business")),
        source=source,
    )
