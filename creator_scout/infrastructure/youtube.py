"""YouTube Shorts discovery through the public YouTube Data API."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .platform_values import optional_int


def parse_iso8601_duration(value: str) -> int | None:
    """Return a YouTube ISO-8601 duration as seconds."""
    match = re.fullmatch(
        r"P(?:(?P<days>\d+)D)?T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?",
        value or "",
    )
    if not match:
        return None
    parts = {name: int(raw or 0) for name, raw in match.groupdict().items()}
    return parts["days"] * 86400 + parts["hours"] * 3600 + parts["minutes"] * 60 + parts["seconds"]


class YouTubeProvider:
    """Small dependency-free client for public YouTube Data API endpoints."""

    API_ROOT = "https://www.googleapis.com/youtube/v3"

    def __init__(
        self,
        api_key: str,
        *,
        relevance_language: str = "ru",
        region_code: str = "",
        timeout: int = 30,
    ) -> None:
        self.api_key = api_key
        self.relevance_language = relevance_language
        self.region_code = region_code.upper().strip()
        self.timeout = timeout

    def _get(self, endpoint: str, **params: Any) -> dict[str, Any]:
        clean_params = {key: value for key, value in params.items() if value not in (None, "")}
        clean_params["key"] = self.api_key
        request = Request(
            f"{self.API_ROOT}/{endpoint}?{urlencode(clean_params)}",
            headers={"Accept": "application/json", "User-Agent": "CreatorScoutAgent/1.0"},
        )
        with urlopen(request, timeout=self.timeout) as response:  # nosec B310: fixed Google API root
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError(f"YouTube {endpoint} returned a non-object response")
        return payload

    def _safe_error(self, error: Exception) -> str:
        message = str(error)
        if self.api_key:
            message = message.replace(self.api_key, "***")
        return re.sub(r"([?&]key=)[^&\s]+", r"\1***", message)

    @staticmethod
    def _thumbnail(snippet: dict[str, Any]) -> str:
        thumbnails = snippet.get("thumbnails") if isinstance(snippet.get("thumbnails"), dict) else {}
        for key in ("maxres", "standard", "high", "medium", "default"):
            item = thumbnails.get(key)
            if isinstance(item, dict) and item.get("url"):
                return str(item["url"])
        return ""

    def discover(
        self,
        queries: list[str],
        *,
        limit_per_query: int = 5,
        max_profiles: int = 12,
        round_number: int = 1,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
        """Discover short-form videos, group them by channel, enrich channels."""
        videos_by_channel: dict[str, list[dict[str, Any]]] = defaultdict(list)
        provenance_by_channel: dict[str, dict[str, Any]] = {}
        issues: list[dict[str, str]] = []

        for query in [value.strip() for value in queries if value.strip()][:3]:
            try:
                search = self._get(
                    "search",
                    part="snippet",
                    q=query,
                    type="video",
                    videoDuration="short",
                    order="relevance",
                    maxResults=max(1, min(25, limit_per_query)),
                    relevanceLanguage=self.relevance_language,
                    regionCode=self.region_code,
                    safeSearch="moderate",
                )
                search_items = [item for item in search.get("items", []) if isinstance(item, dict)]
                video_ids = [
                    str(item.get("id", {}).get("videoId"))
                    for item in search_items
                    if isinstance(item.get("id"), dict) and item.get("id", {}).get("videoId")
                ]
                if not video_ids:
                    continue
                details = self._get(
                    "videos",
                    part="snippet,statistics,contentDetails",
                    id=",".join(video_ids[:50]),
                    maxResults=min(50, len(video_ids)),
                )
            except Exception as error:
                issues.append(
                    {
                        "row": "",
                        "value": query,
                        "reason": f"YouTube API error: {self._safe_error(error)}",
                    }
                )
                continue

            for rank, item in enumerate(details.get("items", []), start=1):
                if not isinstance(item, dict):
                    continue
                snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
                stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
                content = item.get("contentDetails") if isinstance(item.get("contentDetails"), dict) else {}
                channel_id = str(snippet.get("channelId") or "")
                video_id = str(item.get("id") or "")
                duration_seconds = parse_iso8601_duration(str(content.get("duration") or ""))
                # Search API "short" means <4 minutes. YouTube Shorts are at
                # most 3 minutes, so remove the extra minute here. The public
                # API does not expose a definitive Shorts flag/aspect ratio.
                if not channel_id or not video_id or duration_seconds is None or duration_seconds > 180:
                    continue
                video_url = f"https://www.youtube.com/shorts/{video_id}"
                videos_by_channel[channel_id].append(
                    {
                        "url": video_url,
                        "type": "short_form_video",
                        "title": str(snippet.get("title") or ""),
                        "caption": str(snippet.get("description") or ""),
                        "timestamp": str(snippet.get("publishedAt") or ""),
                        "thumbnailUrl": self._thumbnail(snippet),
                        "likesCount": optional_int(stats.get("likeCount")),
                        "commentsCount": optional_int(stats.get("commentCount")),
                        "viewsCount": optional_int(stats.get("viewCount")),
                        "durationSeconds": duration_seconds,
                    }
                )
                if channel_id not in provenance_by_channel:
                    provenance_by_channel[channel_id] = {
                        "identity": f"youtube:{channel_id}",
                        "handle": channel_id,
                        "platform": "youtube",
                        "search_query": query,
                        "search_round": round_number,
                        "search_rank": rank,
                        "source": "youtube-data-api/search",
                        "query_origin": "portrait_youtube",
                        "query_rationale": "YouTube short-form search по признакам портрета",
                    }

        channel_ids = list(videos_by_channel)[:max_profiles]
        if not channel_ids:
            return [], [], issues
        try:
            channel_response = self._get(
                "channels",
                part="snippet,statistics",
                id=",".join(channel_ids[:50]),
                maxResults=min(50, len(channel_ids)),
            )
        except Exception as error:
            issues.append(
                {
                    "row": "",
                    "value": "YouTube channels",
                    "reason": f"YouTube API error: {self._safe_error(error)}",
                }
            )
            return [], list(provenance_by_channel.values()), issues

        profiles: list[dict[str, Any]] = []
        received: set[str] = set()
        for item in channel_response.get("items", []):
            if not isinstance(item, dict):
                continue
            channel_id = str(item.get("id") or "")
            if channel_id not in videos_by_channel:
                continue
            snippet = item.get("snippet") if isinstance(item.get("snippet"), dict) else {}
            stats = item.get("statistics") if isinstance(item.get("statistics"), dict) else {}
            custom_url = str(snippet.get("customUrl") or "").lstrip("@").strip()
            username = custom_url or channel_id
            profiles.append(
                {
                    "username": username,
                    "url": f"https://www.youtube.com/channel/{channel_id}",
                    "full_name": str(snippet.get("title") or username),
                    "bio": str(snippet.get("description") or ""),
                    "followers": optional_int(stats.get("subscriberCount")),
                    "following": None,
                    "posts_count": optional_int(stats.get("videoCount")),
                    "latest_posts": videos_by_channel[channel_id][:8],
                    "related_handles": [],
                    "is_private": False,
                    "is_business": False,
                    "source": "youtube-data-api",
                    "platform": "youtube",
                    "external_id": channel_id,
                }
            )
            received.add(channel_id)
            provenance_by_channel[channel_id]["handle"] = username

        for channel_id in channel_ids:
            if channel_id not in received:
                provenance_by_channel[channel_id].update(
                    {
                        "status": "rejected",
                        "rejection_reason": "youtube_channel_not_returned",
                    }
                )
        return profiles, list(provenance_by_channel.values()), issues
