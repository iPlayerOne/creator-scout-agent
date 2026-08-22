"""Domain model and platform-neutral profile helpers."""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Profile:
    username: str
    url: str
    full_name: str = ""
    bio: str = ""
    followers: int | None = None
    following: int | None = None
    posts_count: int | None = None
    latest_posts: list[dict[str, Any]] = field(default_factory=list)
    related_handles: list[str] = field(default_factory=list)
    is_private: bool = False
    is_business: bool = False
    source: str = ""
    platform: str = "instagram"
    external_id: str = ""


def profile_identity(profile: Profile) -> str:
    platform = (profile.platform or "instagram").lower()
    identifier = profile.external_id or profile.username.lower().lstrip("@")
    return identifier if platform == "instagram" else f"{platform}:{identifier}"


def profile_cache_key(profile: Profile) -> str:
    if (profile.platform or "instagram") == "instagram":
        return profile.username.lower().lstrip("@")
    raw = f"{profile.platform}__{profile.external_id or profile.username}"
    return re.sub(r"[^A-Za-z0-9_.-]", "_", raw)


def display_profile_handle(profile: Profile) -> str:
    value = profile.username.strip().lstrip("@")
    return f"@{value}" if value else profile.full_name or profile.external_id


def profile_from_external_record(record: dict[str, Any]) -> Profile | None:
    try:
        profile = Profile(**record)
    except TypeError:
        return None
    if not profile.username or not profile.url or profile.platform not in {"youtube", "telegram"}:
        return None
    return profile


def coerce_int(value: Any) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(float(str(value).replace(",", "").replace(" ", "")))
    except ValueError:
        return None


def listify(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def post_text(post: dict[str, Any]) -> str:
    return " ".join(str(post.get(key, "")) for key in ("caption", "text", "title"))


def post_image_urls(post: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for key in ("displayUrl", "imageUrl", "thumbnailUrl", "thumbnailDataUrl", "url"):
        value = post.get(key)
        if isinstance(value, str) and value.startswith("data:image/"):
            urls.append(value)
            continue
        # A public post/video URL is evidence, not an image input for vision.
        page_url = re.match(
            r"https?://(?:(?:www\.)?instagram\.com/|(?:www\.)?youtube\.com/|youtu\.be/|t\.me/)",
            str(value or ""),
        )
        if isinstance(value, str) and value.startswith("http") and not page_url:
            urls.append(value)
    return urls


def profile_context(profile: Profile, post_limit: int = 3) -> dict[str, Any]:
    posts = []
    for post in profile.latest_posts[:post_limit]:
        posts.append({
            "post_url": post.get("url") or "",
            "type": post.get("type") or "UNKNOWN",
            "published_at": post.get("timestamp") or post.get("takenAt") or post.get("date") or "UNKNOWN",
            "caption": post_text(post)[:320],
            "likes": coerce_int(post.get("likesCount") or post.get("likes")),
            "comments": coerce_int(post.get("commentsCount") or post.get("comments")),
            "views": coerce_int(post.get("videoViewCount") or post.get("viewsCount") or post.get("views")),
        })
    return {
        "platform": profile.platform,
        "external_id": profile.external_id or "UNKNOWN",
        "url": profile.url,
        "username": profile.username,
        "full_name": profile.full_name or "UNKNOWN",
        "bio": profile.bio or "UNKNOWN",
        "followers": profile.followers if profile.followers is not None else "UNKNOWN",
        "posts": posts,
    }


def public_first_name(profile: Profile) -> str:
    """Use only a first name explicitly displayed in full_name or bio."""
    blocked = {
        "блогер", "обзоры", "одежда", "модные", "капсульный", "гардероб",
        "стилист", "lifestyle", "fashion", "ugc", "навожу", "примерки",
        "подборки", "образы", "повседневная", "распаковки", "покупки",
    }
    first_segment = re.split(r"[|•/]", profile.full_name or "", maxsplit=1)[0].strip()
    match = re.match(r"^([А-ЯЁ][а-яё]{1,19})(?:\s+[А-ЯЁ][а-яё-]{1,24})?(?:\s|$)", first_segment)
    if match and match.group(1).casefold() not in blocked:
        return match.group(1)
    bio_match = re.match(r"^\s*([А-ЯЁ][а-яё]{1,19})(?=\s*[^\w\sА-Яа-яЁё])", profile.bio or "")
    if bio_match and bio_match.group(1).casefold() not in blocked:
        return bio_match.group(1)
    return ""


def profile_content_fingerprint(profile: Profile) -> str:
    """Hash only the fields that can change the semantic/visual card."""
    posts = []
    for post in profile.latest_posts[:8]:
        posts.append({
            "caption": post_text(post)[:500],
            "images": post_image_urls(post)[:2],
            "timestamp": post.get("timestamp") or post.get("takenAt") or post.get("date"),
        })
    payload = {
        "platform": profile.platform,
        "external_id": profile.external_id,
        "username": profile.username,
        "full_name": profile.full_name,
        "bio": profile.bio,
        "posts": posts,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def metric_engagement(profile: Profile) -> float | None:
    values = []
    for post in profile.latest_posts:
        likes = coerce_int(post.get("likesCount") or post.get("likes")) or 0
        comments = coerce_int(post.get("commentsCount") or post.get("comments")) or 0
        if profile.platform == "instagram":
            if profile.followers and profile.followers > 0 and (likes or comments):
                values.append((likes + comments) / profile.followers)
            continue
        views = coerce_int(post.get("videoViewCount") or post.get("viewsCount") or post.get("views")) or 0
        if views > 0 and (likes or comments):
            values.append((likes + comments) / views)
    return statistics.median(values) if values else None
