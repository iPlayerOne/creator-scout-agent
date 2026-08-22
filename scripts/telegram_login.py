#!/usr/bin/env python3
"""Create the Telethon user session required for public-channel discovery."""

from __future__ import annotations

import os
from pathlib import Path

from telethon.sync import TelegramClient

PROJECT_DIR = Path(__file__).resolve().parents[1]


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main() -> int:
    load_env(PROJECT_DIR / ".env")
    api_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    session_value = os.getenv("TELEGRAM_SESSION_PATH", "output/telegram/scout").strip()
    if not api_id.isdigit() or not api_hash:
        raise SystemExit("Заполните TELEGRAM_API_ID и TELEGRAM_API_HASH в .env")

    session_path = Path(session_value).expanduser()
    if not session_path.is_absolute():
        session_path = PROJECT_DIR / session_path
    session_path.parent.mkdir(parents=True, exist_ok=True)

    with TelegramClient(str(session_path), int(api_id), api_hash) as client:
        client.start()
        if not client.is_user_authorized():
            raise SystemExit("Telegram не авторизовал сессию")
    print(f"Telegram session ready: {session_path}.session")
    print("Это секретный файл: не добавляйте его в Git и никому не отправляйте.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
