# Развёртывание dashboard на отдельном VPS

Dashboard запускается отдельным контейнером и слушает только
`127.0.0.1:8088`. Он не открывает новый публичный порт и не вмешивается в
работу VPN или существующего бота. Наружу приложение публикуется через уже
установленный Nginx/Caddy с HTTPS.

## 1. Переменные окружения

На сервере создать `.env` по `.env.example` и заполнить:

```dotenv
APIFY_TOKEN=...
OPENAI_API_KEY=...
OPENAI_MODEL=gpt-4.1-mini
BRAND_NAME=Demo Fashion Brand
PRODUCT_DESCRIPTION=женская одежда бренда
TARGET_LANGUAGE=ru
TARGET_LANGUAGES=ru
TARGET_GEOGRAPHY=Russia, Kazakhstan, Belarus
DASHBOARD_ACCESS_CODE=длинный-случайный-код
DASHBOARD_NAME=Creator Scout
DASHBOARD_DESCRIPTION=Анализ референсной базы и поиск похожих авторов
DASHBOARD_SOURCE_LABEL=Google Sheets · референсная база
DASHBOARD_MAX_SEEDS=10
DASHBOARD_MAX_RUN_SECONDS=900
DASHBOARD_RATE_LIMIT_SECONDS=60
DASHBOARD_FRESH_RUNS=0
ANALYSIS_WORKERS=3
# Опционально: дополнительные площадки discovery
ENABLED_PLATFORMS=instagram
YOUTUBE_API_KEY=
TELEGRAM_API_ID=
TELEGRAM_API_HASH=
TELEGRAM_SESSION_PATH=/app/output/telegram/scout
```

Ключи не добавлять в Git и не передавать в браузер.

Чтобы включить все источники, задать
`ENABLED_PLATFORMS=instagram,youtube,telegram`. После первого `build` один раз
авторизовать Telegram-сессию внутри отдельного volume:

```bash
docker compose -f docker-compose.dashboard.yml run --rm creator-scout \
  python scripts/telegram_login.py
```

Команда интерактивно спросит номер, код Telegram и при необходимости пароль
двухфакторной авторизации. Файл сессии остаётся только в Docker volume.

## 2. Запуск

```bash
docker compose -f docker-compose.dashboard.yml up -d --build
docker compose -f docker-compose.dashboard.yml ps
curl http://127.0.0.1:8088/health
```

Ожидаемый healthcheck:

```json
{"status":"ok"}
```

## 3. Nginx

Создать отдельный поддомен, например `creators.example.com`, и добавить:

```nginx
server {
    listen 443 ssl http2;
    server_name creators.example.com;

    # Здесь остаются существующие настройки сертификата.

    client_max_body_size 1m;

    location / {
        proxy_pass http://127.0.0.1:8088;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 1000s;
    }
}
```

После проверки конфигурации перезагрузить Nginx. Существующие VPN-порты и
контейнеры менять не нужно.

## 4. Что доступно

- `/` — готовый подтверждённый кейс без обращения к платным API;
- `/api/showcase` — запасной сохранённый результат;
- `/api/runs` — защищённый live-запуск основной или другой базы;
- `/health` — проверка состояния контейнера.

Проверка другой базы ограничена десятью референсами; discovery выполняет до
четырёх предметных поисковых раундов. Одновременно допускается только одно
задание. Код доступа передаётся по HTTPS в заголовке и не
сохраняется в браузере.

## 5. Обновление

```bash
docker compose -f docker-compose.dashboard.yml up -d --build
```

Перед обновлением не удалять volume `creator-scout-runs`, если нужна история
последних запусков. Текущая версия хранит статусы заданий в памяти процесса:
после перезапуска старые статусы в интерфейсе исчезнут, но сформированные файлы
останутся в volume.
