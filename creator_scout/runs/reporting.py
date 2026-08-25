"""CSV and human-readable run artifacts."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from ..infrastructure.runtime import atomic_write_text, now_iso


def write_csv(path: Path, rows: Iterable[dict[str, Any]], fields: list[str]) -> None:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for row in rows:
        safe_row = {
            key: json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value
            for key, value in row.items()
        }
        writer.writerow(safe_row)
    atomic_write_text(path, stream.getvalue(), encoding="utf-8-sig")


def build_report(
    mode: str,
    sheet_url: str,
    valid: int,
    excluded: int,
    analyzed_seed_count: int,
    portrait_seed_count: int,
    candidate_count: int,
    finalist_count: int,
    portrait: dict[str, Any],
) -> str:
    return f"""# Creator Scout: отчёт запуска

Дата: {now_iso()}
Режим: `{mode}`
Источник: {sheet_url if mode == 'live' else 'synthetic demo fixture'}

## Результат

- Валидных ссылок из исходника: {valid}
- Исключено на этапе очистки: {excluded}
- Получено и проанализировано референсных профилей: {analyzed_seed_count}
- Включено в портрет после динамической очистки: {portrait_seed_count}
- Кандидатов после discovery: {candidate_count}
- Финалистов: {finalist_count}

## Портрет

{portrait.get('summary', 'UNKNOWN')}

Основные сигналы: {', '.join(portrait.get('core_signals', [])) or 'UNKNOWN'}.
Целевые языки: {portrait.get('target_languages', 'UNKNOWN')}.
Целевая география: {portrait.get('target_geography', 'UNKNOWN')}.
Площадки discovery: {', '.join(portrait.get('enabled_platforms', [])) or 'instagram'}.
Доминирующий кластер: {portrait.get('dominant_cluster_summary', 'UNKNOWN')}.

Поиск выполнялся автоматически раундами до достижения минимального числа
финалистов либо лимита раундов. Точный запрос для каждого найденного профиля
сохранён в `discovery_raw.csv`, а для финалистов — также в `results.csv`.

## Ограничения

1. Публичные данные не доказывают демографию аудитории, реальный охват, цены или готовность к бартеру.
2. Любой финалист требует ручной проверки последних публикаций, медиакита, географии доставки и конфликтующих интеграций.
3. Скрипт создаёт черновики сообщений, но не отправляет их и не выполняет авторассылку.
4. В `demo`-режиме данные синтетические и нужны только для воспроизводимой проверки пайплайна.
"""
