# PKP PLK Train Delay & Punctuality Monitor

> **Repository Status — MVP Core Implemented & Live API Verified:** Production source code (`16` modules in `src/plk_monitor/`), `13` test modules (`124` unit & integration tests in `tests/`), `9` anonymized demo fixtures (`fixtures/`), hardened Docker manifests (`Dockerfile`, `docker-compose.yml`), and GitHub Actions CI (`.github/workflows/ci.yml`) are implemented per [`BLUEPRINT.md`](./BLUEPRINT.md). Live PKP PLK API v1 & `/swagger/v1/swagger.json` contract checks are complete; see [`STATUS.md`](./STATUS.md) for current gate & test status.

A weekend-sized, security-hardened Python + SQLite monitor for the **PKP PLK Open Railway Data API** ([Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html) | [Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1)) designed for sustainable **24/7 operation** under strict Basic-tier rate limits (**100 req/h**, **1,000 req/day**) while generating daily punctuality stats (`<=280`-char `tweet.txt` + `1200x675` Pillow PNG card) locally—with **zero X/Twitter OAuth** required.

---

## Key Engineering & Cybersecurity Highlights

- **Dual-Window Quota Budgeter (`90/h` & `900/day`)**: Enforces a `10%` safety margin below Basic-tier limits (`100/h`, `1,000/day`) and persists `quota_ledger` atomically in SQLite WAL across restarts—counting **every** outbound HTTP request (version checks, deltas, `410` resyncs, retries, and failed calls).
- **Adaptive 24/7 Polling (`736` ticks/day)**: Polls every `90s` during Peak (`06:00–22:00 Europe/Warsaw`, `640` ticks) and `300s` during Idle (`22:00–06:00`, `96` ticks), reserving `119` conditional deltas + `1` optional stats call + `44` retry slots (`MAX_RETRIES=2`), with automatic Two-Call -> Single-Call `since` churn switching.
- **Resilient Single Poller & `stale-if-error` Cache**: Strict `httpx` client (`TLS >= 1.2`, `follow_redirects=False`), clamped `429 Retry-After` (`<= 900s`), full-jitter backoff, `410 Gone` cursor resync, and `InMemoryTTLCache` (`TTL=60s`, single-worker `uvicorn --workers 1`) serving `/status` with `stale: true` and preserved `last_updated` during outages or quota exhaustion.
- **Keyless `--demo` Mode & 9 Anonymized Fixtures**: Run and test end-to-end without a PLK API key via `MockPlkApiClient` behind the `TrainDataProvider` protocol.
- **AppSec & Container Hardening**: Fail-fast `SecretStr` validation (exit `2`), `RedactingFilter` log sanitization (`X-API-Key`, `Authorization`, `Cookie`, query tokens), SSRF-checked HTTPS webhooks, `gitleaks` CI scanning, and non-root `UID 10001` read-only Docker defaults (`tmpfs /tmp` + named volumes `/app/data`, `/app/output`).
- **Local Daily Twitter Card (No X OAuth)**: Scheduled at `23:15 Europe/Warsaw`, generating `tweet.txt` (`<=280` chars), `summary_card.png` (`1200x675`), and `stats.json` under `./output/daily_stats/YYYY-MM-DD/`.

---

## High-Level Architecture

```mermaid
flowchart LR
    Sched["Adaptive Scheduler<br/>16h @ 90s / 8h @ 300s"] --> Budget["Dual-Window Budgeter<br/>90/h & 900/day (SQLite WAL)"]
    Budget -->|Granted| Poller["Single Poller (httpx)<br/>TLS>=1.2, 429/5xx Backoff, 410 Resync"]
    Budget -->|Exhausted| Cache["TTL Cache (60s)<br/>stale-if-error"]
    Poller <-->|data-version / operations| PLK["PKP PLK API v1<br/>or --demo Fixtures"]
    Poller --> Cache
    Cache --> DB[("SQLite WAL<br/>(PostgreSQL-ready)")]
    Cache --> Web["FastAPI /status & /health"]
    DB --> Alerts["Alert Engine<br/>(>=15m / 60m Cooldown)"]
    DB --> Stats["Daily Stats @ 23:15<br/>PNG Card + tweet.txt"]
```

---

## Quota Budget Snapshot (`900 req/day` Effective Cap)

| Budget Slice | Daily Allocation | Hourly / Operational Rule |
|---|---|---|
| Base Scheduled Ticks | `736 req/day` | `16h` Peak @ `90s` (`640`) + `8h` Idle @ `300s` (`96`) |
| Conditional Delta Fetches | `119 req/day` | Auto-switches to Single-Call `since` if churn `> 50%` or `<= 15` left |
| Daily Stats Enrichment | `1 req/day` | Optional `23:15 Europe/Warsaw` `/operations/statistics` call |
| Reserved Retry Pool | `44 req/day` | Covers `22` two-retry bursts (`MAX_RETRIES=2`); peak hour `<= 90/h` |
| **Effective Cap / Safety Buffer** | **`900 req/day`** | `10%` below Basic tier (`100/h`, `1,000/day`) -> `37.5 req/h` avg |

---

## Team Role Ownership

| Role | Owned Scope |
|---|---|
| **Architect / Tech Lead** | Repository layout (`src/plk_monitor/`), end-to-end data flow, dual-window quota math (`90/h`, `900/day`), adaptive polling strategy, verified vs. abstract `TrainDataProvider` contracts |
| **Backend / Networking Engineer** | Single-poller `httpx` client (`TLS >= 1.2`, `429 Retry-After`, `410` resync, full-jitter backoff), SQLite `quota_ledger`, `InMemoryTTLCache` (`stale-if-error`), SQLite WAL DDL + PostgreSQL notes, alerts, FastAPI endpoints, Pillow PNG + tweet generator |
| **Security / AppSec Engineer** | `SecretStr` fail-fast guard, `.env.example` & `.gitignore`, `RedactingFilter` log sanitization, regex/range validation, `ssrf.py` SSRF-checked HTTPS webhooks + IP pinning, safe JSON error responses, `.gitleaks.toml` + CI, non-root `UID 10001` Docker |
| **QA / DevEx Engineer** | 9 anonymized `fixtures/*.json` for keyless `--demo` mode, 13-module `pytest` + `respx` suite (`124` tests), `Dockerfile` & `docker-compose.yml` (`--profile demo` / `--profile live`, `/health`), `G1`–`G11` gates, [`STATUS.md`](./STATUS.md) tracking |

---

## Blueprint Navigation (`BLUEPRINT.md`)

1. [Section 1 — Repository Tree & File Map](./BLUEPRINT.md#1-repository-tree--file-map) (`src/plk_monitor/`, `tests/`, `fixtures/`, Docker, CI, 4-role map)
2. [Section 2 — Architecture, Traffic Flow, API Contracts & Dual-Window Quota Budgeting](./BLUEPRINT.md#2-architecture-traffic-flow-api-contracts--dual-window-quota-budgeting)
3. [Section 3 — Database Schema (SQLite MVP + PostgreSQL Notes)](./BLUEPRINT.md#3-database-schema-sqlite-mvp--postgresql-notes)
4. [Section 4 — Configuration & Environment Specification](./BLUEPRINT.md#4-configuration--environment-specification) (`.env.example`, `config.yaml`, precedence rules)
5. [Section 5 — Security Checklist, Keyless Demo Mode & Verification Gates](./BLUEPRINT.md#5-security-checklist-keyless-demo-mode--verification-gates) (`G1`–`G11`)
6. [Section 6 — Weekend Execution Roadmap](./BLUEPRINT.md#6-weekend-execution-roadmap)

---

## Weekend Execution Roadmap Summary

| Milestone | Focus | Checkpoint |
|---|---|---|
| **Friday Evening** (2.5–3h) | Repo scaffold, `.gitignore`/`.gitleaks.toml`/CI, Pydantic config + `RedactingFilter`, 9 fixtures, 5-table SQLite WAL schema | `ruff`, `mypy`, `gitleaks`, config & redaction unit tests pass |
| **Saturday** (6–7h) | Dual-window `quota_ledger`, `16h/8h` adaptive scheduler, `httpx` poller + `60s` `stale-if-error` cache, alerts + `ssrf.py` guard, `/status` & `/health`, `23:15` Pillow card + `tweet.txt` | All `13` `pytest` modules (`124` tests) pass; `--demo --once --generate-daily-report` succeeds |
| **Sunday** (3–4h) | Non-root `UID 10001` `Dockerfile` & `docker-compose.yml`, docs & live Swagger/API v1 verification, `G1`–`G11` gates & CI green | `ruff`, `mypy`, `pytest`, live API smoke test, and GitHub Actions CI (`lint-type-test`, `secret-scan`, `docker-build-check`) green |

---

## API Grounding & Keyless Quickstart

- **Grounded API References**: [PKP PLK Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html) | [PKP PLK Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1) (`https://pdp-api.plk-sa.pl/api/v1`). Verified live endpoints and OpenAPI schemas: `/swagger/v1/swagger.json`, `/api/v1/data-version`, `/api/v1/operations`, `/api/v1/operations/statistics`, `/api/v1/dictionaries/stations` (`stationId=33506` = `Warszawa Zachodnia`), and `/api/v1/dictionaries/carriers`. In `config.yaml`, `13900`/`53000` remain demo fixture IDs and `schedule_id`/`order_id` remain Abstract/Placeholder route correlation fields.
- **Pre-First-Push Gates (`G1`–`G11`)**: Enforces zero leaked secrets (`gitleaks`), `.gitignore` & `.env.example` checks, exit-code-`2` secret fail-fast, `RedactingFilter` log checks, TLS `>= 1.2` AST assertions, webhook SSRF rejection, `429`/`5xx` retry & `stale-if-error` quota-exhaustion integration tests, non-root `UID 10001` Docker `/health` check, and `ruff`/`mypy`.
- **Keyless Demo Commands**:
  ```bash
  # 1. Verify configuration & secret fail-fast guard
  python -m plk_monitor --check-config

  # 2. Local keyless demo run + daily Twitter card generation (no PLK API key needed)
  python -m plk_monitor --demo --once --generate-daily-report

  # 3. Non-root hardened Docker demo profile (read_only + tmpfs /tmp + uvicorn --workers 1) exposing /status and /health on :8000
  docker compose --profile demo up --build
  ```
- **Daily Local Output Artifacts** (`./output/daily_stats/YYYY-MM-DD/`):
  - `summary_card.png` (`1200x675` Pillow PNG punctuality & top-delays summary card)
  - `tweet.txt` (`<= 280`-char formatted post ready for manual copy/paste; zero X/Twitter OAuth)
  - `stats.json` (structured daily metrics for automated verification)
