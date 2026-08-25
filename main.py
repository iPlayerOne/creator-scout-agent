#!/usr/bin/env python3
"""CLI composition root for Creator Scout."""

from __future__ import annotations

import argparse
import os
import sys

from creator_scout.runs.pipeline import run

DEFAULT_SHEET = os.getenv("DEFAULT_SHEET_URL", "").strip()
DEFAULT_SHEET_NAME = os.getenv("DEFAULT_SHEET_NAME", "Исходник").strip() or "Исходник"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evidence-first creator discovery pipeline")
    parser.add_argument("--mode", choices=("demo", "live"), default="demo")
    parser.add_argument("--sheet-url", default=DEFAULT_SHEET)
    parser.add_argument("--sheet-name", default=DEFAULT_SHEET_NAME)
    parser.add_argument("--seed-handles", default="", help="Необязательный список исходных Instagram handle вместо Google Sheets")
    parser.add_argument("--actor-id", default="apify/instagram-profile-scraper")
    parser.add_argument(
        "--platforms",
        default="",
        help="Платформы discovery через запятую: instagram,youtube,telegram; также ENABLED_PLATFORMS в .env",
    )
    parser.add_argument("--output-dir", default="output/latest")
    parser.add_argument("--cache-dir", default="", help="Необязательный общий кэш профилей для нескольких запусков")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--seed-limit", type=int, default=0, help="Сколько референсов взять; 0 = вся доступная база")
    parser.add_argument("--candidate-limit", type=int, default=15, help="Сколько кандидатов оценить после discovery")
    parser.add_argument(
        "--candidate-handles",
        default="",
        help="Необязательный список @handle через запятую: ручной/внешний пул для проверки",
    )
    parser.add_argument("--verbose", action="store_true", help="Печать этапов запуска в stderr")
    parser.add_argument("--search-limit", type=int, default=10, help="Результатов Apify user-search на запрос")
    parser.add_argument("--search-rounds", type=int, default=3, help="Максимум раундов автоматического расширения поиска")
    parser.add_argument("--queries-per-round", type=int, default=3, choices=(1, 2, 3), help="Сколько поисковых запросов выполнять в одном раунде")
    parser.add_argument("--min-results", type=int, default=3, help="Искать дальше, пока не найдено хотя бы столько финалистов")
    parser.add_argument(
        "--benchmark-pool-size",
        type=int,
        default=0,
        help=(
            "Необязательный режим оценки: не останавливать discovery после первых "
            "финалистов, а собрать до N карточек для слепой ручной разметки"
        ),
    )
    parser.add_argument("--target-languages", default="", help="Обязательный контекст языка поиска; можно задать TARGET_LANGUAGES в .env")
    parser.add_argument("--target-geography", default="", help="Обязательная география поиска; можно задать TARGET_GEOGRAPHY в .env")
    parser.add_argument("--min-fit", type=float, default=65.0)
    parser.add_argument("--min-confidence", type=float, default=0.30)
    parser.add_argument("--no-vision", action="store_true", help="Не скачивать изображения (для дешёвого smoke-теста)")
    parser.add_argument("--profile-model", default="", help="Переопределить модель карточек для воспроизводимого эксперимента")
    parser.add_argument("--judge-model", default="", help="Переопределить модель семантической оценки")
    parser.add_argument("--copy-model", default="", help="Переопределить модель офферов")
    parser.add_argument("--fresh", action="store_true", help="Игнорировать кэш LLM-карточек")
    parser.add_argument("--seed-offset", type=int, default=0, help="Смещение в исходной базе для пакетного сбора")
    parser.add_argument("--use-cached-seeds", action="store_true", help="Строить портрет из ранее собранных референсов")
    parser.add_argument("--reuse-cached-candidates", action="store_true", help="Переоценить локальный кэш кандидатов без поиска и расхода Apify")
    parser.add_argument("--skip-discovery", action="store_true", help="Собрать и проанализировать только референсную базу")
    return parser.parse_args()


if __name__ == "__main__":
    try:
        raise SystemExit(run(parse_args()))
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
