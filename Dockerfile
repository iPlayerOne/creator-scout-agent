FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py prompts.py multiplatform.py export_outreach.py web_app.py ./
COPY creator_scout ./creator_scout
COPY scripts/telegram_login.py ./scripts/telegram_login.py
COPY web ./web
COPY output/final-auto/results.csv ./output/final-auto/results.csv
COPY output/final-auto/discovery_raw.csv ./output/final-auto/discovery_raw.csv
COPY output/final-auto/excluded.csv ./output/final-auto/excluded.csv
COPY output/final-auto/cleaned_seed_profiles.csv ./output/final-auto/cleaned_seed_profiles.csv
COPY output/final-auto/portrait.json ./output/final-auto/portrait.json
COPY output/final-auto/profile_cards.json ./output/final-auto/profile_cards.json
COPY output/final-auto/candidate_cards.json ./output/final-auto/candidate_cards.json
COPY output/final-auto/run_manifest.json ./output/final-auto/run_manifest.json
COPY output/final-auto/evaluation.json ./output/final-auto/evaluation.json

RUN useradd --create-home --uid 10001 dashboard \
    && mkdir -p /app/output/web-runs \
    && mkdir -p /app/output/telegram \
    && chown -R dashboard:dashboard /app/output

USER dashboard
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"

CMD ["uvicorn", "web_app:app", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers"]
