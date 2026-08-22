"""Optional discovery providers for YouTube and Telegram.

The core pipeline owns scoring and LLM calls. Providers only discover public
creators and normalize their public content into dictionaries accepted by the
core ``Profile`` dataclass. Neither provider sends outreach messages.
"""

from __future__ import annotations

import base64
import io
import json
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    from PIL import Image, ImageOps
except ImportError:  # Optional only for Telegram media thumbnails.
    Image = None
    ImageOps = None


def _coerce_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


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
                issues.append({
                    "row": "", "value": query,
                    "reason": f"YouTube API error: {self._safe_error(error)}",
                })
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
                videos_by_channel[channel_id].append({
                    "url": video_url,
                    "type": "short_form_video",
                    "title": str(snippet.get("title") or ""),
                    "caption": str(snippet.get("description") or ""),
                    "timestamp": str(snippet.get("publishedAt") or ""),
                    "thumbnailUrl": self._thumbnail(snippet),
                    "likesCount": _coerce_int(stats.get("likeCount")),
                    "commentsCount": _coerce_int(stats.get("commentCount")),
                    "viewsCount": _coerce_int(stats.get("viewCount")),
                    "durationSeconds": duration_seconds,
                })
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
            issues.append({
                "row": "", "value": "YouTube channels",
                "reason": f"YouTube API error: {self._safe_error(error)}",
            })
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
            profiles.append({
                "username": username,
                "url": f"https://www.youtube.com/channel/{channel_id}",
                "full_name": str(snippet.get("title") or username),
                "bio": str(snippet.get("description") or ""),
                "followers": _coerce_int(stats.get("subscriberCount")),
                "following": None,
                "posts_count": _coerce_int(stats.get("videoCount")),
                "latest_posts": videos_by_channel[channel_id][:8],
                "related_handles": [],
                "is_private": False,
                "is_business": False,
                "source": "youtube-data-api",
                "platform": "youtube",
                "external_id": channel_id,
            })
            received.add(channel_id)
            provenance_by_channel[channel_id]["handle"] = username

        for channel_id in channel_ids:
            if channel_id not in received:
                provenance_by_channel[channel_id].update({
                    "status": "rejected",
                    "rejection_reason": "youtube_channel_not_returned",
                })
        return profiles, list(provenance_by_channel.values()), issues


def telegram_reaction_count(message: Any) -> int:
    reactions = getattr(message, "reactions", None)
    results = getattr(reactions, "results", None) or []
    return sum(int(getattr(item, "count", 0) or 0) for item in results)


class TelegramProvider:
    """Telegram user-client discovery via Telethon (optional dependency)."""

    def __init__(self, api_id: int, api_hash: str, session_path: str) -> None:
        self.api_id = api_id
        self.api_hash = api_hash
        self.session_path = str(Path(session_path).expanduser())

    @staticmethod
    def _thumbnail_data_url(client: Any, message: Any) -> str:
        """Download a small public preview without persisting Telegram media."""
        if Image is None or ImageOps is None or not getattr(message, "media", None):
            return ""
        try:
            photo = getattr(message, "photo", None)
            raw = (
                client.download_media(photo, file=bytes)
                if photo is not None
                else client.download_media(message, file=bytes, thumb=-1)
            )
            if not isinstance(raw, bytes) or not raw or len(raw) > 12 * 1024 * 1024:
                return ""
            image = Image.open(io.BytesIO(raw)).convert("RGB")
            image = ImageOps.contain(image, (640, 640))
            output = io.BytesIO()
            image.save(output, format="JPEG", quality=72, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(output.getvalue()).decode("ascii")
        except Exception:
            return ""

    @staticmethod
    def _message_record(message: Any, username: str, thumbnail_data_url: str = "") -> dict[str, Any]:
        date = getattr(message, "date", None)
        return {
            "url": f"https://t.me/{username}/{getattr(message, 'id', '')}",
            "type": "channel_post",
            "title": "",
            "caption": str(getattr(message, "message", None) or ""),
            "timestamp": date.isoformat() if isinstance(date, datetime) else "",
            "likesCount": telegram_reaction_count(message),
            "commentsCount": None,
            "viewsCount": _coerce_int(getattr(message, "views", None)),
            "forwardsCount": _coerce_int(getattr(message, "forwards", None)),
            "thumbnailDataUrl": thumbnail_data_url,
        }

    def discover(
        self,
        queries: list[str],
        *,
        limit_per_query: int = 10,
        max_profiles: int = 12,
        round_number: int = 1,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, str]]]:
        issues: list[dict[str, str]] = []
        try:
            from telethon import functions  # type: ignore
            from telethon.sync import TelegramClient  # type: ignore
        except ImportError:
            return [], [], [{
                "row": "", "value": "telegram",
                "reason": "Для Telegram установите optional dependency: pip install telethon",
            }]

        client = TelegramClient(self.session_path, self.api_id, self.api_hash)
        messages_by_channel: dict[int, list[Any]] = defaultdict(list)
        chats: dict[int, Any] = {}
        provenance: dict[int, dict[str, Any]] = {}
        try:
            client.connect()
            if not client.is_user_authorized():
                raise RuntimeError(
                    "Telegram session не авторизована. Сначала запустите scripts/telegram_login.py локально."
                )
            for query in [value.strip() for value in queries if value.strip()][:3]:
                try:
                    for rank, message in enumerate(
                        client.iter_messages(None, search=query, limit=max(1, min(50, limit_per_query))),
                        start=1,
                    ):
                        chat = message.get_chat()
                        username = str(getattr(chat, "username", None) or "").strip()
                        channel_id = int(getattr(chat, "id", 0) or 0)
                        if not channel_id or not username or not bool(getattr(chat, "broadcast", False)):
                            continue
                        chats[channel_id] = chat
                        messages_by_channel[channel_id].append(message)
                        provenance.setdefault(channel_id, {
                            "identity": f"telegram:{channel_id}",
                            "handle": username,
                            "platform": "telegram",
                            "search_query": query,
                            "search_round": round_number,
                            "search_rank": rank,
                            "source": "telegram-client-api/search-global",
                            "query_origin": "portrait_telegram",
                            "query_rationale": "Глобальный поиск публичных постов Telegram по признакам портрета",
                        })
                        if len(chats) >= max_profiles:
                            break
                except Exception as error:
                    issues.append({"row": "", "value": query, "reason": f"Telegram search error: {error}"})
                if len(chats) >= max_profiles:
                    break

            profiles: list[dict[str, Any]] = []
            for channel_id, chat in list(chats.items())[:max_profiles]:
                username = str(getattr(chat, "username", ""))
                try:
                    history = list(client.iter_messages(chat, limit=8))
                except Exception:
                    history = messages_by_channel[channel_id]
                subscribers = _coerce_int(getattr(chat, "participants_count", None))
                try:
                    full = client(functions.channels.GetFullChannelRequest(chat))
                    subscribers = _coerce_int(getattr(full.full_chat, "participants_count", None)) or subscribers
                    about = str(getattr(full.full_chat, "about", None) or "")
                except Exception:
                    about = ""
                post_records = []
                visual_count = 0
                for message in history[:8]:
                    thumbnail = ""
                    if visual_count < 4:
                        thumbnail = self._thumbnail_data_url(client, message)
                        visual_count += int(bool(thumbnail))
                    post_records.append(self._message_record(message, username, thumbnail))
                profiles.append({
                    "username": username,
                    "url": f"https://t.me/{username}",
                    "full_name": str(getattr(chat, "title", None) or username),
                    "bio": about,
                    "followers": subscribers,
                    "following": None,
                    "posts_count": None,
                    "latest_posts": post_records,
                    "related_handles": [],
                    "is_private": False,
                    "is_business": False,
                    "source": "telegram-client-api",
                    "platform": "telegram",
                    "external_id": str(channel_id),
                })
            return profiles, list(provenance.values()), issues
        except Exception as error:
            issues.append({"row": "", "value": "telegram", "reason": str(error)})
            return [], list(provenance.values()), issues
        finally:
            client.disconnect()
