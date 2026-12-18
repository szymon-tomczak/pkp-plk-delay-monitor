# PKP PLK Train Delay & Punctuality Monitor

> **Repository Status — MVP Complete, Live API Verified & Static Board Published:** `18` source modules in [`src/plk_monitor/`](./src/plk_monitor/), `15` test modules (`161` unit & integration tests in [`tests/`](./tests/)), `9` anonymized demo fixtures ([`fixtures/`](./fixtures/)), static dark station board ([`site_dist/`](./site_dist/)), hardened Docker manifests ([`Dockerfile`](./Dockerfile), [`docker-compose.yml`](./docker-compose.yml)), and GitHub Actions workflows ([`ci.yml`](./.github/workflows/ci.yml), [`live_monitor.yml`](./.github/workflows/live_monitor.yml)). Current verification and open items are tracked in [`STATUS.md`](./STATUS.md).

A security-hardened Python + SQLite monitor for the **PKP PLK Open Railway Data API** ([Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html) | [Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1)) designed for **24/7 operation** under Basic-tier rate limits (**100 req/h**, **1,000 req/day**), paired with a read-only static web board published to GitHub Pages (`gh-pages`).

---

## Key Capabilities & Engineering Highlights

- **6 Live-Verified Monitoring Hubs (All Carriers)**: Tracks `Kraków Główny` (`80416`), `Tarnów` (`80630`), `Jasło` (`83410`), `Krosno` (`83501`), `Rzeszów Główny` (`82669`), and `Warszawa Zachodnia` (`33506`) in [`config.yaml`](./config.yaml) without carrier filtering (`IC`, `PR`/POLREGIO, `KMŁ`, `KM`, `SKM`, etc.), plus nationwide daily statistics from `/api/v1/operations/statistics`.
- **Dual-Window Quota Budgeter (`90/h` & `900/day`)**: Enforces a `10%` safety margin below Basic-tier limits (`100/h`, `1,000/day`) and persists `quota_ledger` atomically in SQLite WAL across restarts—counting **every** outbound HTTP request (version checks, deltas, `410` resyncs, statistics, retries, and failed calls).
- **Adaptive 24/7 Polling (`736` ticks/day)**: Polls every `90s` during Peak (`06:00–22:00 Europe/Warsaw`, `640` ticks) and `300s` during Idle (`22:00–06:00`, `96` ticks), reserving `119` conditional deltas + `1` stats call + `44` retry slots (`MAX_RETRIES=2`), with automatic Two-Call -> Single-Call `since` churn switching and Dynamic Pacing Guard.
- **Resilient Single Poller & `stale-if-error` Cache**: Strict `httpx` client (`TLS >= 1.2`, `follow_redirects=False`), clamped `429 Retry-After` (`<= 900s`), full-jitter backoff, `410 Gone` cursor resync, `/api/v1/schedules` metadata enrichment cached in SQLite, and `InMemoryTTLCache` (`TTL=60s`, single-worker `uvicorn --workers 1`) serving `/status` with `stale: true` during outages or quota exhaustion.
- **Alerts & Daily JSON Summary**: `AlertEngine` triggers console or SSRF-guarded HTTPS webhook alerts on delays `>= 15` min or cancellations with `60`-min persistent cooldown; `DailyReportGenerator` writes `./output/daily_stats/YYYY-MM-DD/stats.json` at `23:15 Europe/Warsaw` or via `--generate-daily-report`.
- **Static Dark Station Board & Safe `gh-pages` Publishing**: [`site_export.py`](./src/plk_monitor/site_export.py) exports local SQLite (opened read-only, `0` API calls) to [`site_dist/stats.json`](./site_dist/stats.json) on a unique-course-per-day basis; [`site_dist/`](./site_dist/) renders KPI cards, nationwide `network_stats`, an interactive SVG station map, carrier/station/search filters, a 14-day trend chart, and a detail modal with a 28-train Tarnów PKP Intercity SVG consist catalog + `ZKA Krosno → Zagórz` notice; [`site_publish.py`](./src/plk_monitor/site_publish.py) pushes only the 4 allowlisted static files to `gh-pages`.
- **Serverless GitHub Actions LIVE Automation**: [`live_monitor.yml`](./.github/workflows/live_monitor.yml) runs `python -m plk_monitor --once` on a `*/30 * * * *` schedule (or `workflow_dispatch`), persists `data/monitor_live.db` via `actions/cache`, and publishes `site_dist/` to `gh-pages` daily after `23:15 Europe/Warsaw` (or immediately with `force_publish=true`).
- **Keyless `--demo` Mode & AppSec Hardening**: Run and test offline via `MockPlkApiClient` + `9` fixtures (`fixtures/`), fail-fast `SecretStr` guard (exit `2`), `RedactingFilter` log sanitization, `gitleaks` CI scanning, and non-root `UID 10001` read-only Docker defaults (`tmpfs /tmp`, `/app/data`, `/app/output`).

---

## High-Level Architecture

```mermaid
flowchart LR
    Sched["Adaptive Scheduler<br/>16h @ 90s / 8h @ 300s<br/>(or GH Actions --once)"] --> Budget["Dual-Window Budgeter<br/>90/h & 900/day (SQLite WAL)"]
    Budget -->|Granted| Poller["Single Poller (httpx)<br/>TLS>=1.2, 429/5xx Backoff, 410 Resync"]
    Budget -->|Exhausted| Cache["TTL Cache (60s)<br/>stale-if-error"]
    Poller <-->|data-version / operations / schedules / stats| PLK["PKP PLK API v1<br/>or --demo Fixtures"]
    Poller --> Cache
    Poller --> DB[("SQLite WAL<br/>7 Tables")]
    Cache --> Web["FastAPI /status & /health"]
    DB --> Alerts["Alert Engine<br/>(>=15m / 60m Cooldown)"]
    DB --> Stats["Daily Stats @ 23:15<br/>output/daily_stats/.../stats.json"]
    DB -->|Read-Only Export| Export["site_export.py (0 API calls)<br/>site_dist/stats.json"]
    Export -->|Allowlist 4 files| Pages["site_publish.py -> gh-pages<br/>Dark Station Board UI"]
```

---

## Quota Budget Snapshot (`900 req/day` Effective Cap)

| Budget Slice | Daily Allocation | Hourly / Operational Rule |
|---|---|---|
| Base Scheduled Ticks | `736 req/day` | `16h` Peak @ `90s` (`640`) + `8h` Idle @ `300s` (`96`) |
| Conditional Delta Fetches | `119 req/day` | Auto-switches to Single-Call `since` if churn `> 50%` or `<= 15` left |
| Daily Stats Enrichment | `1 req/day` | Optional `/operations/statistics` call |
| Reserved Retry Pool | `44 req/day` | Covers `22` two-retry bursts (`MAX_RETRIES=2`); peak hour `<= 90/h` |
| **Effective Cap / Safety Buffer** | **`900 req/day`** | `10%` below Basic tier (`100/h`, `1,000/day`) -> `37.5 req/h` avg |

---

## Blueprint Navigation (`BLUEPRINT.md`)

1. [Section 1 — Repository Tree & File Map](./BLUEPRINT.md#1-repository-tree--file-map) (`src/plk_monitor/`, `site_dist/`, `tests/`, `fixtures/`, Docker, CI/Live Workflows)
2. [Section 2 — Architecture, Traffic Flow, API Contracts & Dual-Window Quota Budgeting](./BLUEPRINT.md#2-architecture-traffic-flow-api-contracts--dual-window-quota-budgeting)
3. [Section 3 — Database Schema (SQLite MVP + PostgreSQL Notes)](./BLUEPRINT.md#3-database-schema-sqlite-mvp--postgresql-notes) (7 SQLite WAL tables)
4. [Section 4 — Configuration & Environment Specification](./BLUEPRINT.md#4-configuration--environment-specification) (`.env.example`, `config.yaml`, precedence rules)
5. [Section 5 — Security Checklist, Keyless Demo Mode & Verification Gates](./BLUEPRINT.md#5-security-checklist-keyless-demo-mode--verification-gates) (`G1`–`G11`)
6. [Section 6 — Deployment & Operational Modes](./BLUEPRINT.md#6-deployment--operational-modes) (Continuous Server/Docker vs. Serverless GitHub Actions)

---

## API Grounding & Quickstart

- **Grounded API References**: [PKP PLK Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html) | [PKP PLK Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1) (`https://pdp-api.plk-sa.pl/api/v1`). Verified live endpoints and OpenAPI schemas: `/swagger/v1/swagger.json`, `/api/v1/data-version`, `/api/v1/operations`, `/api/v1/operations/statistics`, `/api/v1/schedules`, `/api/v1/dictionaries/stations`, and `/api/v1/dictionaries/carriers`.
- **Keyless Demo & Static Site Commands**:
  ```bash
  # 1. Verify configuration & secret fail-fast guard
  python -m plk_monitor --check-config

  # 2. Local keyless demo run + daily JSON summary (no PLK API key needed)
  python -m plk_monitor --demo --once --generate-daily-report

  # 3. Export local SQLite to static web dashboard JSON (0 API calls) and dry-run publish
  python -m plk_monitor.site_export --demo
  python -m plk_monitor.site_publish --dry-run

  # 4. Non-root hardened Docker demo profile (read_only + tmpfs /tmp + uvicorn --workers 1)
  docker compose --profile demo up --build
  ```
- **Output Artifacts**:
  - `./output/daily_stats/YYYY-MM-DD/stats.json` — structured daily punctuality report (`DailyReportGenerator`).
  - `./site_dist/stats.json` — read-only unique-course export (`site_export.py`) consumed by the static dashboard (`index.html`, `styles.css`, `app.js`).
