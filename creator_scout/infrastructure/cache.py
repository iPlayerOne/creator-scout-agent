"""Persistent profile-card cache and compact vision inputs."""

from __future__ import annotations

import base64
import io
import json
from dataclasses import asdict
from pathlib import Path
from urllib.request import Request, urlopen

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - reported only in live vision mode
    Image = ImageOps = None  # type: ignore

from ..core.domain import Profile, post_image_urls, profile_cache_key, profile_identity
from .runtime import atomic_write_bytes, atomic_write_text


class Cache:
    def __init__(self, output_dir: Path, fresh: bool = False, cache_dir: Path | None = None) -> None:
        self.root = cache_dir or (output_dir / "cache")
        self.cards = self.root / "profile_cards"
        self.images = self.root / "contact_sheets"
        self.llm_responses = self.root / "llm_responses"
        self.fresh = fresh
        self.cards.mkdir(parents=True, exist_ok=True)
        self.images.mkdir(parents=True, exist_ok=True)
        self.llm_responses.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _atomic_json(path: Path, value: object, *, indent: int | None = None) -> None:
        """Replace complete JSON files atomically so interrupted runs do not corrupt shared cache."""
        atomic_write_text(
            path,
            json.dumps(value, ensure_ascii=False, indent=indent),
        )

    def load_llm_response(self, fingerprint: str) -> object | None:
        """Return a successful response for the exact same model request."""
        path = self.llm_responses / f"{fingerprint}.json"
        if self.fresh or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return payload.get("value") if payload.get("version") == 1 else None

    def save_llm_response(self, fingerprint: str, value: object) -> None:
        """Atomically persist only validated, successful provider responses."""
        path = self.llm_responses / f"{fingerprint}.json"
        self._atomic_json(path, {"version": 1, "value": value})

    def load_card(self, username: str) -> dict | None:
        path = self.cards / f"{username}.json"
        if self.fresh or not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def save_card(self, username: str, card: dict) -> None:
        self._atomic_json(self.cards / f"{username}.json", card, indent=2)

    def load_reference_analysis(self, fingerprint: str) -> dict | None:
        path = self.root / "reference_analysis.json"
        if self.fresh or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if payload.get("fingerprint") != fingerprint or not isinstance(payload.get("analysis"), dict):
            return None
        return payload["analysis"]

    def save_reference_analysis(self, fingerprint: str, analysis: dict) -> None:
        path = self.root / "reference_analysis.json"
        self._atomic_json(
            path,
            {"fingerprint": fingerprint, "analysis": analysis},
            indent=2,
        )

    def _merge_profiles(self, filename: str, profiles: list[Profile]) -> None:
        path = self.root / filename
        existing: dict[str, dict] = {}
        if path.exists():
            try:
                existing = {
                    profile_identity(Profile(**item)): item for item in json.loads(path.read_text(encoding="utf-8"))
                }
            except (OSError, json.JSONDecodeError, KeyError, TypeError):
                existing = {}
        for profile in profiles:
            existing[profile_identity(profile)] = asdict(profile)
        self._atomic_json(path, list(existing.values()), indent=2)

    def add_seed_profiles(self, profiles: list[Profile]) -> None:
        self._merge_profiles("seed_profiles.json", profiles)

    def seed_profiles(self) -> list[Profile]:
        path = self.root / "seed_profiles.json"
        if not path.exists():
            return []
        try:
            return [Profile(**item) for item in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, json.JSONDecodeError, TypeError):
            return []

    def add_candidate_profiles(self, profiles: list[Profile]) -> None:
        self._merge_profiles("candidate_profiles.json", profiles)

    def candidate_profiles(self, handles: list[str]) -> list[Profile]:
        profiles = self.all_candidate_profiles()
        records = {profile.username: profile for profile in profiles if profile.platform == "instagram"}
        return [records[handle] for handle in handles if handle in records]

    def all_candidate_profiles(self) -> list[Profile]:
        path = self.root / "candidate_profiles.json"
        if not path.exists() or self.fresh:
            return []
        try:
            return [Profile(**item) for item in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, json.JSONDecodeError, TypeError):
            return []

    def has_visual(self, profile: Profile) -> bool:
        path = self.images / f"{profile_cache_key(profile)}.jpg"
        return path.is_file() and path.stat().st_size > 0


def make_contact_sheet(profile: Profile, cache: Cache) -> tuple[str | None, int]:
    """Download public thumbnails and return one small data URL for vision."""
    if Image is None or ImageOps is None:
        return None, 0
    target = cache.images / f"{profile_cache_key(profile)}.jpg"
    if target.exists() and not cache.fresh:
        try:
            raw = target.read_bytes()
            Image.open(io.BytesIO(raw)).verify()
            return "data:image/jpeg;base64," + base64.b64encode(raw).decode(), 1
        except (OSError, ValueError):
            pass
    images = []
    seen = set()
    for post in profile.latest_posts[:8]:
        for url in post_image_urls(post):
            if url in seen:
                continue
            seen.add(url)
            try:
                if url.startswith("data:image/"):
                    header, encoded = url.split(",", 1)
                    mime = header[5:].split(";", 1)[0]
                    raw = base64.b64decode(encoded, validate=True)
                else:
                    request = Request(
                        url,
                        headers={
                            "User-Agent": "Mozilla/5.0 (compatible; CreatorScout/1.0)",
                            "Accept": "image/avif,image/webp,image/png,image/jpeg,*/*;q=0.8",
                        },
                    )
                    with urlopen(request, timeout=10) as response:
                        mime = response.headers.get_content_type()
                        raw = response.read(5 * 1024 * 1024 + 1)
                if mime not in {"image/jpeg", "image/png", "image/webp"} or len(raw) > 5 * 1024 * 1024:
                    continue
                images.append(Image.open(io.BytesIO(raw)).convert("RGB"))
            except Exception:
                continue
            if len(images) == 4:
                break
        if len(images) == 4:
            break
    if not images:
        return None, 0
    sheet = Image.new("RGB", (1024, 1024), "#f4f1ee")
    slots = [(0, 0), (512, 0), (0, 512), (512, 512)]
    for image, position in zip(images, slots):
        thumb = ImageOps.contain(image, (500, 500))
        x = position[0] + (512 - thumb.width) // 2
        y = position[1] + (512 - thumb.height) // 2
        sheet.paste(thumb, (x, y))
    encoded_sheet = io.BytesIO()
    sheet.save(encoded_sheet, format="JPEG", quality=85, optimize=True)
    raw = encoded_sheet.getvalue()
    atomic_write_bytes(target, raw)
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode(), len(images)
