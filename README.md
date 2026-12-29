# PKP PLK Train Delay & Punctuality Monitor

A security-hardened Python + SQLite monitor for the **PKP PLK Open Railway Data API** ([Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html) | [Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1)) designed for 24/7 operation within Basic-tier rate limits (**100 req/h**, **1,000 req/day**), paired with a read-only Polish static station board published to GitHub Pages (`gh-pages`).

> **Note:** Automatic GitHub Actions `schedule` polling is currently disabled due to multi-hour free-tier cron delays. Use manual `workflow_dispatch`, keyless `--demo` mode, or continuous local/Docker execution instead. See [`docs/STATUS.md`](./docs/STATUS.md) for current verification state and open items.

---

## Key Features

- **6 live-verified hubs (all carriers):** Tracks `Kraków Główny` (`80416`), `Tarnów` (`80630`), `Jasło` (`83410`), `Krosno` (`83501`), `Rzeszów Główny` (`82669`), and `Warszawa Zachodnia` (`33506`) in [`config.yaml`](./config.yaml) without carrier filtering, plus nationwide daily counters from `/api/v1/operations/statistics`.
- **Dual-window quota budgeter (`90/h` & `900/day`):** Enforces a `10%` safety margin below Basic-tier limits and persists `quota_ledger` atomically in SQLite WAL across restarts, counting every outbound HTTP call.
- **Adaptive polling & resilience:** `90s` peak (`06:00–22:00 Europe/Warsaw`) / `300s` idle (`22:00–06:00`), automatic Two-Call -> Single-Call `since` switching, TLS `>= 1.2`, bounded retries with clamped `429 Retry-After`, `410 Gone` cursor resync, and `InMemoryTTLCache` (`stale-if-error`).
- **Alerts & daily summary:** Console or SSRF-guarded HTTPS webhook alerts (`>= 15m` delay or cancellation, `60m` persistent per-course cooldown) and daily `stats.json` summaries at `10:00 Europe/Warsaw` (`output/daily_stats/YYYY-MM-DD/stats.json`).
- **Static web board & safe publishing:** [`site_export.py`](./src/plk_monitor/site_export.py) exports local SQLite (read-only, `0` API calls) to [`site_dist/stats.json`](./site_dist/stats.json). The Polish dark station board in [`site_dist/`](./site_dist/) displays KPI cards, nationwide stats, a clickable SVG network map, URL-routed station arrivals/departures boards (same-day upcoming trains paginated by `5`), and a 14-day trend chart. [`site_publish.py`](./src/plk_monitor/site_publish.py) pushes only the 4 allowlisted static files to `gh-pages`.
- **Security hardening:** Fail-fast `SecretStr` guard (exit `2`), log/exception/CRLF redaction, HTTP security headers, `gitleaks` CI scanning, and non-root `UID 10001` read-only Docker defaults.

---

## Architecture

```mermaid
flowchart LR
    Sched["Adaptive Scheduler<br/>16h @ 90s / 8h @ 300s<br/>(or GH Actions --once)"] --> Budget["Dual-Window Budgeter<br/>90/h & 900/day (SQLite WAL)"]
    Budget -->|Granted| Poller["Single Poller (httpx)<br/>TLS>=1.2, 429/5xx Backoff, 410 Resync"]
    Budget -->|Exhausted| Cache["TTL Cache (60s)<br/>stale-if-error"]
    Poller <-->|API v1 or --demo| PLK["PKP PLK API v1<br/>or Fixtures"]
    Poller --> Cache
    Poller --> DB[("SQLite WAL<br/>7 Tables")]
    Cache --> Web["FastAPI /status & /health"]
    DB --> Alerts["Alert Engine<br/>(>=15m / 60m Cooldown)"]
    DB --> Stats["Daily Stats @ 10:00<br/>output/daily_stats/.../stats.json"]
    DB -->|Read-Only Export| Export["site_export.py (0 API calls)<br/>site_dist/stats.json"]
    Export -->|4-File Allowlist| Pages["site_publish.py -> gh-pages"]
```

---

## Quickstart

### 1. Local Installation

```bash
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 2. Keyless Demo Mode (no API key required)

```bash
# Validate configuration
python -m plk_monitor --check-config

# Run one offline demo cycle and generate daily stats.json
python -m plk_monitor --demo --once --generate-daily-report

# Export demo SQLite to site_dist/stats.json (0 API calls) and dry-run publish
python -m plk_monitor.site_export --demo
python -m plk_monitor.site_publish --dry-run
```

> The `site_dist/stats.json` file committed in `main` is a generated **demo** snapshot (`"demo_mode": true`); live snapshots are published to `gh-pages` via [`live_monitor.yml`](./.github/workflows/live_monitor.yml).

### 3. Live Mode (requires PKP PLK API key)

```bash
cp .env.example .env
# Set DEMO_MODE=false and PLK_API_KEY=<your-key> in .env
python -m plk_monitor --check-config
python -m plk_monitor
```

### 4. Docker (non-root, read-only rootfs)

```bash
docker compose --profile demo up --build
```

For live mode, configure `PLK_API_KEY` and run `docker compose --profile live up --build`.

---

## Documentation

- [`docs/BLUEPRINT.md`](./docs/BLUEPRINT.md) — Detailed architecture, quota math, SQLite DDL, API contract grounding, AppSec controls, and verification gates (`G1`–`G11`).
- [`docs/STATUS.md`](./docs/STATUS.md) — Implementation checklist, verification results, and open items.
- [`AGENTS.md`](./AGENTS.md) — Repository guidelines and conventions for coding assistants.
- [`LICENSE`](./LICENSE) — MIT License.

---

## Disclaimer — AI-Assisted Development & Affiliation

- **AI-assisted development:** This project was written with the help of AI coding assistants. The author's role was prompting, setting requirements and direction, reviewing behavior, and verifying outputs rather than hand-writing the codebase line by line.
- **Commit history:** The Git history on `main` is intentionally left as-is (rapid iteration between `2026-12-17` and `2026-12-19`, ~35 commits), including incremental fixes, documentation syncs, and design pivots (such as replacing the earlier Tarnów consist catalog with station arrivals/departures boards).
- **No official affiliation:** This is an independent, private educational/informational project unaffiliated with PKP PLK S.A., PKP Intercity S.A., or any PKP group company. Review the code and configuration independently before relying on it for anything critical.
