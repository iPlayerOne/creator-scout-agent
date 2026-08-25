# Creator Scout

[![CI](https://github.com/iPlayerOne/creator-scout-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/iPlayerOne/creator-scout-agent/actions/workflows/ci.yml)

Evidence-first pipeline for creator discovery. The
pipeline analyses a reference set, discovers similar public creators, applies
a reproducible Fit formula, records inspectable evidence, and drafts outreach
for human approval.

The project is one deployable modular monolith with explicit boundaries:

- `creator_scout/core/` contains platform-independent domain types and schemas;
- `analysis/`, `discovery/`, `ranking/`, and `outreach/` own business capabilities;
- `ports/` declares provider contracts and `infrastructure/` implements them;
- `runs/` orchestrates a run, persists artifacts and evaluates quality;
- `benchmark/` owns human feedback and blinded offline evaluation;
- `api/` is a thin FastAPI delivery layer with explicit dependency wiring;
- `web_app.py` is only the six-line ASGI entry point.

Instagram/Apify, YouTube Data API and Telegram Client API live in separate
adapters. Optional Telegram dependencies are not imported by the YouTube path,
and provider factories can be replaced independently in tests.

LLMs interpret profile content and draft outreach. Deterministic code owns the
saved score, evidence validation, quality gates, and the human approval boundary.
Profile analysis, reference curation, portrait construction, candidate matching
and outreach are separate services sharing one provider-neutral LLM gateway.
Typed `ProfileCard`, `CreatorPortrait`, and `CandidateMatch` contracts reject
invalid semantic output before it reaches ranking or persistence.
Candidate evaluation, deterministic shortlist policy and mutable batch state
are separate components. A malformed candidate is recorded as a local
`evaluation_failed` audit event instead of aborting the complete batch.
Run progress crosses the CLI/dashboard boundary as typed events rather than
parsed display text. Completed finalists and manifests are validated against
versioned contracts; SQLite stores an explicit lifecycle and retry metadata.

Repeated runs fingerprint the complete reference input together with the model,
prompts, schemas, language, geography, platforms and vision mode. An unchanged
reference set reuses its curated cards and portrait. Heuristic fallback caused
by a configured but unavailable LLM is never promoted into this cache.

## Architecture

```mermaid
flowchart LR
    UI[CLI / Dashboard] --> UC[Application use cases]
    UC --> A[Analysis]
    UC --> D[Discovery]
    UC --> R[Ranking + evidence]
    UC --> O[Outreach]
    UC --> RUN[Run artifacts]
    D --> PORTS[Provider ports]
    PORTS --> INFRA[Apify / YouTube / Telegram]
    A --> LLM[LLM gateway]
    API[FastAPI routes] --> UC
```

This is a modular monolith, not a swarm. Model judgment is used only for
semantic tasks; ordinary application operations remain normal functions.

## Quick start without API keys

Python 3.11+ is required.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r requirements-dev.txt
python main.py --mode demo --no-vision --output-dir output/final-auto
python scripts/evaluate_run.py --output-dir output/final-auto
python -m unittest discover -p "test_*.py" -v
```

The demo uses synthetic creators and does not call OpenAI, Apify, YouTube, or
Telegram. A successful quality gate checks score reproduction, evidence
grounding, artifact hashes, manual approval, and accidental secret exposure.

## Dashboard

```bash
source .venv/bin/activate
uvicorn web_app:app --host 127.0.0.1 --port 8080
```

Open <http://127.0.0.1:8080>. The saved showcase is synthetic. New live runs
remain protected and require configured credentials.

The same keyless showcase can be started in the production container:

```bash
docker build -t creator-scout .
docker run --rm -p 127.0.0.1:8080:8080 creator-scout
```

For a live run, pass configured values explicitly with `--env-file .env`.
The image does not contain the local `.env` file or provider credentials.

The **Последний результат** button restores the newest completed live run,
including locally archived contact sheets. It falls back to the synthetic
showcase only when no live result exists. Expired provider image URLs are not
retried until the corresponding profile data changes.

An authorized reviewer can approve or reject every finalist and select a
structured reason. Decisions are persisted in SQLite with an append-only audit
trail. `GET /api/feedback/{run_id}` reports review coverage and, only after the
whole shortlist is labelled, `Precision@K` and `NDCG@K`.

The **Разметка** tab is a separate blinded benchmark: it hides model Fit,
rank and rejection reason until one reviewer has labelled the complete pool.
For a useful live pool, enable **Собрать расширенный набор** before a
run. This deliberately spends more provider/LLM quota and is therefore opt-in.
The zero-build frontend keeps HTTP transport in `web/api-client.js`, shared
run/view state in `app.js`, and large feature views in `candidate-view.js` and
`benchmark-view.js`. No frontend build tool is required.

## Live mode

Copy `.env.example` to `.env`, then set at least `APIFY_TOKEN` and one source:

- `DEFAULT_SHEET_URL`, or
- `--sheet-url`, or
- `--seed-handles`.

Add `OPENAI_API_KEY` for structured semantic and visual analysis. Without it,
the pipeline uses a labelled heuristic fallback.

```bash
python main.py --mode live --sheet-url "https://docs.google.com/spreadsheets/d/.../edit"
```

After one successful collection, an offline provider rerun can use only the
persisted cache: `--use-cached-seeds --reuse-cached-candidates`. It still calls
the configured LLM when its model/prompt signature changes, but does not call
Apify or require the original sheet URL.

Optional discovery adapters support YouTube Shorts and public Telegram
channels. They are not needed for the offline demo.

## Reliability boundaries

Already implemented:

- strict structured-output schemas;
- model retry and fallback inside one gateway;
- fixed scoring weights and product-fit gate;
- evidence tied to provider URLs and excerpts;
- immutable run manifest with artifact hashes;
- offline quality gate and CI;
- human approval before outreach;
- persistent approve/reject feedback and ranking metrics;
- versioned blinded benchmark with Precision@5, NDCG@5, pool Recall@20 and inter-reviewer agreement;
- persistent dashboard jobs, idempotent start and safe retry after interruption.
- per-candidate failure isolation with an explicit audit status.

The pipeline worker still runs inside the API process. A server restart marks
an active job as `interrupted` and lets the user retry it with the saved input.
If parallel runs or automatic resume become necessary, the next step is a
separate worker queue and PostgreSQL—not additional agents.

See [ARCHITECTURE.md](ARCHITECTURE.md) and [EVALUATION.md](EVALUATION.md) for
the detailed design and quality checks.
