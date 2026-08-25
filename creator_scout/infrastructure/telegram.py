"""Telegram public-channel discovery through an authorized user session."""

from __future__ import annotations

import base64
import io
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from .platform_values import optional_int

try:
    from PIL import Image, ImageOps
except ImportError:  # Optional only for Telegram media thumbnails.
    Image = None
    ImageOps = None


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
    def _message_record(
        message: Any,
        username: str,
        thumbnail_data_url: str = "",
    ) -> dict[str, Any]:
        date = getattr(message, "date", None)
        return {
            "url": f"https://t.me/{username}/{getattr(message, 'id', '')}",
            "type": "channel_post",
            "title": "",
            "caption": str(getattr(message, "message", None) or ""),
            "timestamp": date.isoformat() if isinstance(date, datetime) else "",
            "likesCount": telegram_reaction_count(message),
            "commentsCount": None,
            "viewsCount": optional_int(getattr(message, "views", None)),
            "forwardsCount": optional_int(getattr(message, "forwards", None)),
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
            return (
                [],
                [],
                [
                    {
                        "row": "",
                        "value": "telegram",
                        "reason": "Для Telegram установите optional dependency: pip install telethon",
                    }
                ],
            )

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
                    messages = client.iter_messages(
                        None,
                        search=query,
                        limit=max(1, min(50, limit_per_query)),
                    )
                    for rank, message in enumerate(messages, start=1):
                        chat = message.get_chat()
                        username = str(getattr(chat, "username", None) or "").strip()
                        channel_id = int(getattr(chat, "id", 0) or 0)
                        if not channel_id or not username or not bool(getattr(chat, "broadcast", False)):
                            continue
                        chats[channel_id] = chat
                        messages_by_channel[channel_id].append(message)
                        provenance.setdefault(
                            channel_id,
                            {
                                "identity": f"telegram:{channel_id}",
                                "handle": username,
                                "platform": "telegram",
                                "search_query": query,
                                "search_round": round_number,
                                "search_rank": rank,
                                "source": "telegram-client-api/search-global",
                                "query_origin": "portrait_telegram",
                                "query_rationale": "Глобальный поиск публичных постов Telegram по признакам портрета",
                            },
                        )
                        if len(chats) >= max_profiles:
                            break
                except Exception as error:
                    issues.append(
                        {
                            "row": "",
                            "value": query,
                            "reason": f"Telegram search error: {error}",
                        }
                    )
                if len(chats) >= max_profiles:
                    break

            profiles: list[dict[str, Any]] = []
            for channel_id, chat in list(chats.items())[:max_profiles]:
                username = str(getattr(chat, "username", ""))
                try:
                    history = list(client.iter_messages(chat, limit=8))
                except Exception:
                    history = messages_by_channel[channel_id]
                subscribers = optional_int(getattr(chat, "participants_count", None))
                try:
                    full = client(functions.channels.GetFullChannelRequest(chat))
                    subscribers = optional_int(getattr(full.full_chat, "participants_count", None)) or subscribers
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
                profiles.append(
                    {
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
                    }
                )
            return profiles, list(provenance.values()), issues
        except Exception as error:
            issues.append({"row": "", "value": "telegram", "reason": str(error)})
            return [], list(provenance.values()), issues
        finally:
            client.disconnect()
