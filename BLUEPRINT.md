# PKP PLK Train Delay & Punctuality Monitor — MVP Technical Architecture & Specification

> **Document Status:** Implemented MVP Architecture & Technical Reference (core `src/plk_monitor/` modules, 13-module `tests/` suite, `fixtures/`, Docker manifests, and GitHub Actions CI implemented; live PKP PLK API v1 & `/swagger/v1/swagger.json` verified — see [`STATUS.md`](./STATUS.md)).
> **Runtime Stack:** Python `>= 3.11` (`Dockerfile` uses `python:3.12-slim`) + SQLite (`WAL` mode) for local MVP, with PostgreSQL-compatible migration notes.
> **Integrity & Grounding:** PKP PLK API endpoints, auth headers, rate-limit tiers, query parameters, and delta/timezone behaviors cite the official documentation ([Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html), [Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1)) and were cross-checked against live `/swagger/v1/swagger.json` and authenticated API v1 responses (`/data-version`, `/operations`, `/operations/statistics`, `/dictionaries/stations`, `/dictionaries/carriers`). Unverified or environment-dependent behaviors (live `429`/`410` headers, optional `trainNumber`/`carrierCode` fallback, and `config.yaml` demo/correlation fields) remain isolated behind `TrainDataProvider` and explicitly marked **Abstract / Placeholder Contracts**.

---

## 1. Repository Tree & File Map

### 1.1 Implemented Repository Tree

```text
pkp_plk_delay_monitor/
├── .github/
│   └── workflows/
│       └── ci.yml                              # Ruff, mypy, pytest, gitleaks secret scan, Docker build check
├── .dockerignore                               # Excludes .git, .env*, data/, output/, caches, tests/ from image context
├── .env.example                                # Safe env var template (PLK_API_KEY blank; zero real secrets)
├── .gitignore                                  # Excludes .env*, *.db*, data/, output/, logs/, caches, .venv/
├── .gitleaks.toml                              # Secret-scanning rules (X-API-Key, Bearer, ApiKey patterns + allowlists)
├── config.yaml                                 # Tracked routes/stations, polling schedule, quota & alert config
├── pyproject.toml                              # Python >=3.11 metadata, deps, ruff, mypy, pytest settings
├── Dockerfile                                  # Multi-stage python:3.12-slim, non-root UID 10001, HEALTHCHECK
├── docker-compose.yml                          # Read-only rootfs, cap_drop ALL, demo/live profiles, named volumes
├── README.md                                   # Portfolio GitHub landing page & quickstart navigation
├── BLUEPRINT.md                                # This 6-deliverable technical architecture & specification
├── STATUS.md                                   # Live implementation, gate & CI verification checklist
├── fixtures/                                   # 9 anonymized JSON fixtures for keyless --demo & offline tests
│   ├── data_version_v1.json                    # Initial GET /api/v1/data-version payload
│   ├── data_version_v2.json                    # Bumped dataVersion GUID triggering conditional delta fetch
│   ├── operations_normal.json                  # On-time runs for tracked stations/trains (nested trains/stations DTO)
│   ├── operations_delayed.json                 # Delay >= 15m breach + cancellation scenario (nested trains/stations DTO)
│   ├── operations_empty_delta.json             # Valid 200 delta response with empty trains & removedTrains
│   ├── operations_statistics.json              # Daily network statistics fixture (OperationStatisticsDto)
│   ├── error_410.json                          # Expired/invalid ?since= cursor triggering full baseline resync
│   ├── error_429.json                          # Rate-limit exceeded payload (with Retry-After simulation)
│   └── error_503.json                          # Upstream transient service unavailable payload
├── src/
│   └── plk_monitor/                            # 16 implemented Python modules
│       ├── __init__.py                         # Package version & public metadata
│       ├── __main__.py                         # Enables `python -m plk_monitor`
│       ├── main.py                             # PollerService, CLI (--demo, --once, --check-config, --generate-daily-report), ASGI factory
│       ├── config.py                           # Precedence loader (CLI > Env/.env > config.yaml > defaults), SecretStr
│       ├── logging_config.py                   # Structured JSON/console logging + RedactingFilter
│       ├── models.py                           # Typed domain models (TrainSnapshot, AlertEvent, QuotaStatus, DailyStats)
│       ├── api_contract.py                     # TrainDataProvider protocol, LivePlkApiClient & MockPlkApiClient
│       ├── http_client.py                      # Single-poller httpx.AsyncClient (TLS >=1.2, full-jitter backoff, 429/410)
│       ├── quota.py                            # Dual-window budgeter (90/h, 900/day effective caps, SQLite ledger)
│       ├── scheduler.py                        # Adaptive 16h peak (90s) / 8h idle (300s) + churn mode + pacing guard
│       ├── cache.py                            # CacheProtocol, InMemoryTTLCache (TTL=60s) & stale-if-error semantics
│       ├── storage.py                          # SQLite WAL repository & PostgreSQL-ready StorageProtocol
│       ├── alerts.py                           # Delay/cancellation threshold evaluator, persistent cooldown, webhook dispatch
│       ├── ssrf.py                             # SSRF URL/DNS guard, private IP rejection, IP pinning + SNI hostname
│       ├── daily_stats.py                      # 23:15 Europe/Warsaw aggregator, Pillow 1200x675 PNG + <=280-char tweet
│       └── web.py                              # FastAPI /status (cache/DB only) & /health endpoints, safe error handler
└── tests/                                      # 13-module offline deterministic test matrix (124 tests, pytest + respx)
    ├── conftest.py                             # Temp SQLite DB, frozen UTC/Europe/Warsaw clocks, respx fixtures
    ├── unit/
    │   ├── test_rate_limiter.py                # 90/h & 900/day caps, retry reserve, restart persistence
    │   ├── test_scheduler.py                   # 90s peak / 300s idle, DST transitions, Two-Call <-> Single-Call switch
    │   ├── test_http_retry.py                  # 429 Retry-After clamping, 5xx full-jitter backoff, 410 resync, TLS
    │   ├── test_cache_stale.py                 # TTL=60s freshness, stale-if-error fallback, cold-start 503 state
    │   ├── test_alert_dedup.py                 # >=15m & cancellation triggers, 60m cooldown across restarts
    │   ├── test_security_redaction.py          # Header/query-param log redaction & AST check against verify=False
    │   ├── test_config_validation.py           # Precedence rules, fail-fast exit 2 on missing key, regex/bounds checks
    │   ├── test_ssrf_guard.py                  # Webhook HTTPS-only, private/loopback/metadata IP rejection
    │   ├── test_api_contract.py                # DataVersionResponse, nested/shortened /operations, OperationStatisticsDto
    │   └── test_daily_report.py                # Punctuality math, <=280-char tweet.txt, 1200x675 PNG verification
    └── integration/
        ├── test_poller_e2e.py                  # Full poller loop, 429/5xx bursts, 91st/901st quota exhaustion fallback
        ├── test_api_status_health.py           # /status stale-if-error JSON, query validation, safe 500, /health 503
        └── test_demo_cli.py                    # Keyless --demo --once --generate-daily-report & ASGI lifespan checks
```

### 1.2 Four-Role Ownership Map

| Path / Component | Primary Owner | Secondary Reviewer | Concrete Responsibility |
|---|---|---|---|
| `BLUEPRINT.md`, `src/plk_monitor/models.py`, `api_contract.py`, `__init__.py` | Architect / Tech Lead | Backend / Networking | System boundaries, dual-window quota math, `TrainDataProvider` protocol separating verified PLK paths from abstract fallbacks |
| `src/plk_monitor/main.py`, `__main__.py`, `http_client.py`, `quota.py`, `scheduler.py`, `cache.py`, `storage.py`, `alerts.py`, `daily_stats.py`, `web.py`, `config.yaml` | Backend / Networking Engineer | Architect / Tech Lead | Single-poller `httpx` client, SQLite `quota_ledger`, adaptive scheduler, `InMemoryTTLCache` + `stale-if-error`, SQLite WAL DDL, alerts, Pillow PNG + tweet generator, FastAPI endpoints |
| `src/plk_monitor/config.py`, `logging_config.py`, `ssrf.py`, `.env.example`, `.gitignore`, `.gitleaks.toml`, `.github/workflows/ci.yml` (secret scan) | Security / AppSec Engineer | QA / DevEx | Fail-fast `SecretStr` validation (exit `2`), `RedactingFilter`, TLS `>= 1.2`, input regex/range checks, SSRF DNS filter & IP pinning, safe error JSON, `gitleaks` CI |
| `README.md`, `STATUS.md`, `pyproject.toml`, `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `.github/workflows/ci.yml`, `fixtures/*.json`, `tests/**` | QA / DevEx Engineer | Security / AppSec | 9 anonymized fixtures, keyless `--demo` UX, 13-module `pytest`/`respx` suite (`124` tests), non-root `UID 10001` container & healthcheck, `G1`–`G11` gates |

---

## 2. Architecture, Traffic Flow, API Contracts & Dual-Window Quota Budgeting

### 2.1 End-to-End Architecture & Traffic Flow

```mermaid
flowchart TD
    S["Adaptive Scheduler<br/>Peak 16h @ 90s / Idle 8h @ 300s<br/>(Europe/Warsaw)"] -->|Poll Tick| P["Single Poller<br/>LivePlkApiClient | MockPlkApiClient"]
    P -->|1. Acquire Request Token| Q["Dual-Window Budgeter<br/>Effective Caps: 90/h & 900/day<br/>+ 44/day Retry Reserve"]
    Q <-->|Atomic Read/Write| DB[("SQLite WAL DB<br/>quota_ledger, poller_state")]
    Q -->|Denied: QuotaExhausted| C["Cache Layer<br/>InMemoryTTLCache (TTL=60s)<br/>stale-if-error enabled"]
    Q -->|Granted| H["Single HTTP Client<br/>httpx.AsyncClient (TLS >= 1.2)<br/>429 Retry-After + Full Jitter"]
    H -->|Two-Call or Single-Call since| API["PKP PLK API v1<br/>/data-version & /operations"]
    API -->|410 Gone| P
    API -->|429 / 5xx / Timeout after retries| C
    API -->|200 OK Normalized DTO| C
    C -->|Persist Snapshots| DB2[("SQLite WAL DB<br/>delay_snapshots, tracked_routes")]
    C -->|Read Only: last_updated + stale| W["FastAPI /status & /health<br/>Zero Upstream API Calls"]
    DB2 -->|Evaluate Threshold| A["Alert Engine<br/>Delay >= 15m or Cancelled<br/>sent_alerts 60m Cooldown"]
    A -->|Emit Once/Cooldown| OUT1["Console / HTTPS SSRF-Guarded Webhook"]
    DB2 -->|23:15 Europe/Warsaw or CLI| D["DailyReportGenerator<br/>Local SQLite + Optional 1 Stats Call"]
    D -->|No X OAuth| OUT2["output/daily_stats/YYYY-MM-DD/<br/>summary_card.png + tweet.txt + stats.json"]
```

**Step-by-Step Execution Flow:**
1. **Adaptive Scheduler** wakes every `90s` during Peak (`06:00–21:59 Europe/Warsaw`, `16h`) and every `300s` during Idle (`22:00–05:59 Europe/Warsaw`, `8h`).
2. **Single Poller** requests authorization from `DualWindowBudgeter.acquire(purpose)` **before every outbound HTTP attempt** (version check, delta fetch, `410` baseline resync, daily statistics, and each retry).
3. **Budget Check & Isolation**: If `hourly_used >= 90` or `daily_used >= 900` (or a non-retry request would consume the reserved retry pool), `QuotaExhaustedError` is raised without opening a socket; consumers read the last-known-good snapshot from `Cache` (`stale-if-error`).
4. **Versioned / Delta Polling**:
   - In **Two-Call Mode** (default when rolling 1h churn `<= 50%`, `delta_fetches_remaining > 15`, Dynamic Pacing Guard is inactive, and `available_poll_budget > 2`), the poller calls `GET /api/v1/data-version`. If the returned `dataVersion` matches `poller_state['last_data_version']`, the tick finishes with **1 HTTP request**. If it changed, the poller acquires a second token and calls `GET /api/v1/operations?since={last_data_version}&stations={csv}`.
   - In **Single-Call `since` Mode** (automatic fallback when rolling 1h churn `> 50%`, `delta_fetches_remaining <= 15`, Dynamic Pacing Guard is active, or `available_poll_budget <= 2`), the poller directly calls `GET /api/v1/operations?since={last_data_version}&stations={csv}` in **1 HTTP request**.
   - On **HTTP `410 Gone`**, the poller deletes `last_data_version` from `poller_state` and performs one budget-approved full baseline fetch (`since=None`).
5. **Cache & Persistence**: Successful normalized responses update `InMemoryTTLCache` (`CACHE_TTL_SECONDS=60`, `last_updated=<UTC ISO-8601>`, `stale=False`) and persist deduplicated observations into `delay_snapshots` + `poller_state`.
6. **Downstream Consumers**:
   - `/status` and `/health` **never** trigger upstream PKP PLK API calls. `/status` serves from cache (`stale: false` if age `<= 60s`, or `stale: true` with original `last_updated` via `stale-if-error` when upstream fails or quota is exhausted; `503` only on empty cold-start cache).
   - `AlertEngine` checks `effective_delay_minutes >= ALERT_DELAY_THRESHOLD_MINUTES` (`15`) or `CANCELLED` status, verifies no active cooldown row exists via `sent_alerts.cooldown_until > now_utc` (indexed by `idx_sent_alerts_cooldown`, avoiding fixed bucket-boundary gaps), and persists deduplication state in `sent_alerts` (`ALERT_COOLDOWN_MINUTES=60`).
   - `DailyReportGenerator` runs at `23:15 Europe/Warsaw` (or via `--generate-daily-report`) and writes local Twitter summary artifacts without X/Twitter OAuth.

---

### 2.2 PKP PLK API Contract Grounding (Verified vs. Abstract)

References: [PKP PLK Swagger UI](https://pdp-api.plk-sa.pl/swagger/index.html) | [PKP PLK Scalar UI](https://pdp-api.plk-sa.pl/scalar/v1) | OpenAPI JSON: `https://pdp-api.plk-sa.pl/swagger/v1/swagger.json`

#### A. Verified Anchors (Grounded in `pdp-api.plk-sa.pl` Docs, Live `/swagger/v1/swagger.json` & Live API v1)
- **Base URL & Versioning**: `https://pdp-api.plk-sa.pl/api/v1` (supports path `/api/v1/...`, header `X-Api-Version: 1.0`, or query `?api-version=1.0`).
- **Authentication**: API key header `X-API-Key: <key>` (verified on live API; `Authorization: Bearer <key>` and `Authorization: ApiKey <key>` also documented).
- **Rate-Limit Tiers & 429**: Basic (`100 req/hour`, `1,000 req/day`), Standard (`500/h`, `5,000/day`), Premium (`2,000/h`, `20,000/day`); breaches return `HTTP 429 Too Many Requests`.
- **Verified Endpoints & DTO Schemas**:
  - `GET /api/v1/data-version` (`200 OK`) — returns `dataVersion`, `schedulesVersion`, `operationsVersion`, `timestamp` (UTC with 7-digit `.NET` fractional seconds + `Z`).
  - `GET /api/v1/operations` (and `/api/v1/operations/shortened`, `200 OK`) — query params: `stations` (comma-separated station IDs), `carriersInclude`, `carriersExclude`, `since` (`dataVersion` GUID), `page` (int, default `1`), `pageSize` (int, clamped `1..5000` in `LivePlkApiClient`), `withPlanned=true`. Returns `generatedAt`, `dataVersion`, `pagination` (`page`, `pageSize`, `hasNextPage`), nested `trains[]` (`scheduleId`, `orderId`, `operatingDate`, `trainStatus` codes `S`/`P`/`C`/`X`/`Q`, `stations[]` with `stationId`, `plannedArrival`, `actualArrival`, `plannedDeparture`, `actualDeparture`, `arrivalDelayMinutes`, `departureDelayMinutes`, `isCancelled`), top-level `stations` map (e.g. `{"33506": "Warszawa Zachodnia"}`), optional `removedTrains`, and shortened DTO aliases (`dv`, `ts`, `pg`, `tr`, `st`, `rm`, `adm`, `ddm`, `pa`, `aa`, `pd`, `ad`, `cn`).
  - `GET /api/v1/operations/statistics` (`200 OK`) — query `?date=YYYY-MM-DD`; returns `OperationStatisticsDto` (`generatedAt`, `date`, `totalTrains`, `notStarted`, `inProgress`, `completed`, `cancelled`, `partialCancelled`).
  - `GET /api/v1/dictionaries/stations` (`200 OK`) — station IDs and names (verified live: `stationId=33506` = `Warszawa Zachodnia`).
  - `GET /api/v1/dictionaries/carriers` (`200 OK`) — carrier dictionary verified on live API.
  - `GET /api/v1/fields/{endpoint}` (+ `/csv`) — maps shortened acronym keys (`dv`, `ts`, `adm`, `ddm`, `aa`, `ad`, `pa`, `pd`, `cn`) to full field names.
- **Delta & Timezone Semantics**:
  - `/operations` returns `dataVersion` (`dv`) in body (and supports `X-Data-Version` header fallback).
  - `?since={dataVersion}` returns updated/new full records plus `removedTrains` (`page=1`); expired/invalid `since` returns **`HTTP 410 Gone`** (triggers cursor delete + baseline refresh without `since`).
  - `generatedAt` (`timestamp`/`ts`) is **UTC** (`Z`, up to 7 fractional digits normalized in `api_contract.py`), whereas station timestamps (`plannedArrival`/`pa`, `actualArrival`/`aa`, `plannedDeparture`/`pd`, `actualDeparture`/`ad`) are **naive local `Europe/Warsaw` time** (CET/CEST) without offset; `arrivalDelayMinutes` (`adm`) and `departureDelayMinutes` (`ddm`) default to `0` when omitted.

#### B. Remaining Abstract / Placeholder Contracts & Fallbacks
While `/swagger/v1/swagger.json` and core live endpoints have been verified, the following compatibility layers and unexercised edge behaviors remain isolated inside `TrainDataProvider` (`src/plk_monitor/api_contract.py`) and `config.yaml`:

| Contract Surface | Abstract / Placeholder & Fallback Design | Current Verification Status |
|---|---|---|
| `trainNumber` / `carrierCode` on `/operations` | Live `trains[]` items may omit `trainNumber`/`carrierCode`; `api_contract.py` maps from `tracked_routes` (`(station_id, schedule_id)` or `station_id`) or falls back to `TRN <scheduleId>` | Verified fallback in `test_api_contract.py` |
| Legacy flat `operations[]` & `data-version` bare string | Retained in `parse_operations_response` / `parse_data_version_response` alongside verified Swagger DTOs | Offline unit-tested |
| `GET /api/v1/operations/statistics` punctuality split | `OperationStatisticsDto` reports status counts (`notStarted`, `inProgress`, `completed`, `cancelled`, `partialCancelled`) without `onTime`/`delayed`; local SQLite `delay_snapshots` remain primary | Verified against live `200 OK` response |
| `HTTP 429` headers & reset boundary | Honors `Retry-After` / `X-RateLimit-*` if present, falls back to exponential backoff + jitter; `QUOTA_TIMEZONE=UTC` + `10%` safety margin absorbs boundary skew | Covered by offline `respx` + `fixtures/error_429.json`; live `429` not triggered |
| `/data-version` quota billing | Conservatively assumed to consume the same `100/h` & `1,000/day` bucket (every outbound HTTP request is counted) | Conservative pre-send accounting |
| `config.yaml` route IDs & demo station IDs | `station_id=33506` (`Warszawa Zachodnia`) is live-verified; `13900`/`53000` remain demo fixture IDs and `schedule_id`/`order_id` remain Abstract/Placeholder correlation fields | `33506` verified; `13900`/`53000` & `schedule_id`/`order_id` placeholder |

```python
# src/plk_monitor/api_contract.py — Protocol Signature (Blueprint Specification)
class TrainDataProvider(Protocol):
    async def check_data_version(self) -> DataVersionResult: ...
    async def fetch_operations(
        self,
        stations: list[str],
        carriers_include: list[str] | None = None,
        since: str | None = None,
        page: int = 1,
        page_size: int = 1000,
    ) -> OperationsDeltaPage: ...
    async def fetch_daily_statistics(self, operating_date: date) -> DailyNetworkStats | None: ...
# Implementations: LivePlkApiClient (httpx) and MockPlkApiClient (fixtures/ for --demo)
```

---

### 2.3 Reconciled Dual-Window Quota Budgeting Math

| Parameter | Formula / Value | Notes |
|---|---|---|
| Hard Basic Tier Caps | `100 req/hour`, `1,000 req/day` | `1,000 / 24 = 41.67 req/hour` max 24h average |
| Safety Margin (`PLK_SAFETY_MARGIN_PERCENT=10`) | `10%` untouched buffer | Absorbs server clock / sliding-window boundary skew |
| **Effective Hourly Cap** | `floor(100 * 0.90) = 90 req/hour` | `10 req/hour` hard safety reserve; Pydantic enforces `>= 1` |
| **Effective Daily Cap** | `floor(1000 * 0.90) = 900 req/day` | `100 req/day` hard safety reserve (`37.5 req/h` avg `< 41.67`); Pydantic enforces `>= 1` |
| Peak Window (`06:00–22:00 Europe/Warsaw`, `16h`) | `16 * 3600 / 90 = 640 ticks/day` | `40 ticks/hour` at `POLL_INTERVAL_PEAK_SECONDS=90` |
| Idle Window (`22:00–06:00 Europe/Warsaw`, `8h`) | `8 * 3600 / 300 = 96 ticks/day` | `12 ticks/hour` at `POLL_INTERVAL_IDLE_SECONDS=300` |
| **Total Base Scheduled Ticks** | `640 + 96 = 736 ticks/day` | 1 base HTTP request per scheduled tick |

**Daily Effective Budget Partition (`900 req/day` Total):**
1. **`736 req/day`** — Base scheduled poll ticks (`640` peak + `96` idle).
2. **`119 req/day`** — Conditional delta fetches (`GET /api/v1/operations?since=...`) triggered when `dataVersion` changes in Two-Call mode.
3. **`1 req/day`** — Optional daily network statistics enrichment (`GET /api/v1/operations/statistics` at `23:15 Europe/Warsaw`; skipped if budget low).
4. **`44 req/day`** — **Reserved Retry Pool** (`priority=RETRY` only; at `MAX_RETRIES=2`, covers up to `22` full two-retry failure bursts/day).
- **Daily Sum Check**: `736 + 119 + 1 + 44 = 900 req/day <= 900` effective cap (`< 1,000` hard cap).
- **Peak Hour Worst-Case Check**: `40` peak ticks in Two-Call mode (every tick detects a change) = `40 * 2 = 80 req/hour`, plus `10` hourly retry buffer = `80 + 10 = 90 req/hour <= 90` effective hourly cap.

**Automatic Churn Protection & Dynamic Pacing Guard:**
1. **Two-Call -> Single-Call `since` Switch**: The poller starts in Two-Call mode (`data-version` -> conditional `operations?since=`) while `delta_fetches_today < 119`, rolling 1-hour version-change churn is `<= 50%`, Dynamic Pacing Guard is inactive, and `available_poll_budget > 2`. Whenever rolling 1-hour churn exceeds `50%`, `delta_fetches_remaining <= 15`, Dynamic Pacing Guard is active, **OR** `available_poll_budget <= 2`, the poller automatically switches to **Single-Call `since` mode** (`GET /api/v1/operations?since={last_data_version}&stations=...` directly). Each tick then costs **1 request total** (`736 + 1 + 44 = 781 req/day`), guaranteeing `119 req/day` headroom and preventing spending the final budget slot on `/data-version` alone.
2. **Dynamic Pacing Guard (`QUOTA_TIMEZONE`-Pinned)**: Both `remaining_seconds_in_quota_day` and `remaining_scheduled_ticks` MUST terminate at the next `00:00` reset in `QUOTA_TIMEZONE` (converted to UTC—never `TIMEZONE` midnight, which would miscompute `86,100s` at `00:05 CET` / `23:05 UTC`). When `available_poll_budget < remaining_scheduled_ticks`, the scheduler activates Dynamic Pacing Guard (forcing Single-Call `since` mode) and widens the polling interval clamped to both the quota reset boundary and `3600s`:
   `effective_interval = min(max(base_interval, ceil(remaining_seconds_in_quota_day / max(1, available_poll_budget))), remaining_seconds_in_quota_day, 3600)`
   (and when inactive, `effective_interval = min(base_interval, remaining_seconds_in_quota_day)`), ensuring at most hourly re-evaluation when depleted and waking cleanly at `QUOTA_TIMEZONE` midnight reset.
3. **Strict Request Accounting Invariant**: **Every** outbound HTTP request—version checks, delta fetches, `410` baseline resyncs, daily statistics calls, retries, and failed calls—is atomically incremented in `quota_ledger` (`hour` and `day` rows) **before** socket send.

---

### 2.4 Single-Poller HTTP Client, Cache & Daily Twitter Card Design

- **Single-Poller HTTP Client (`http_client.py`)**:
  - `httpx.AsyncClient` configured with explicit `ssl.SSLContext` (`ssl.create_default_context()`, `minimum_version = TLSv1_2`, `verify_mode = CERT_REQUIRED`, `check_hostname = True`), `follow_redirects = False` (prevents `X-API-Key` leakage across redirects), and `httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0)`.
  - **Bounded Retries (`MAX_RETRIES=2`, max 3 total attempts)**: Retries ONLY on `TimeoutException`, `ConnectError`, `HTTP 429`, and `500/502/503/504`. Fails fast on `400/401/403/404/422`.
  - **`HTTP 429` Handling**: Parses `Retry-After` as either a strict non-negative ASCII integer (`value.strip().isascii() and value.strip().isdigit()`) or an RFC 7231 HTTP-date via `email.utils.parsedate_to_datetime(...)` with explicit naive-timezone normalization (`if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)` before subtracting `now_utc`), clamped to `[1, RETRY_AFTER_MAX_SECONDS]` (`900s`). If `Retry-After` is absent or malformed (negative, float, `NaN`/`inf`, unparseable), falls back to exponential backoff + full jitter. If clamped sleep exceeds remaining poll window or retry budget is exhausted, aborts retries and signals cache fallback.
  - **Exponential Backoff + Full Jitter**: `sleep_seconds = random.uniform(0.0, min(RETRY_BACKOFF_CAP_SECONDS, RETRY_BACKOFF_BASE_SECONDS * (2 ** attempt)))` (`BASE=2.0`, `CAP=60.0`).
  - **`HTTP 410 Gone` Handling**: Discards `last_data_version` in `poller_state` and executes a single budget-approved baseline fetch (`since=None`).
- **Cache & HTTP API Layer (`cache.py`, `web.py`)**:
  - `CacheProtocol` defines `get_with_stale(key) -> tuple[CachedSnapshot | None, bool]` and `set(key, payload, ttl_seconds)`.
  - MVP uses `InMemoryTTLCache` (`CACHE_TTL_SECONDS=60`, monotonic clock), which requires a **single-worker runtime invariant (`uvicorn --workers 1`, `--no-server-header`, `log_config=None`)** so multiple worker processes do not duplicate the Single Poller or split cache state; `RedisCache` can be swapped in via `CacheProtocol` without modifying `/status` or `scheduler.py`.
  - **`stale-if-error` & `/status` / `/health`**: If `age > 60s` and upstream fails (`429`/`5xx`/timeout) or quota is exhausted, `GET /status` returns `200 OK` with `stale: true`, `data_status: "stale-if-error"`, and the preserved `last_updated` UTC timestamp (`503 Service Unavailable` only on empty cold-start cache), triggering **0** upstream calls. Query params are validated (`route_id` `\A[A-Za-z0-9_-]{1,32}\Z` via `AfterValidator`, `limit=50` `1..200`, `offset=0` `0..10000`; invalid input returns `422`, valid unknown `route_id` returns `200` with `routes: []` when cache is initialized). `GET /health` runs `SELECT 1` (`200` or `503`); `API_DOCS_ENABLED=false` disables `/docs`, `/redoc`, and `/openapi.json` (`docs_url=None, redoc_url=None, openapi_url=None`).
- **Daily Twitter Summary & PNG Card Generator (`daily_stats.py`)**:
  - Runs daily at `DAILY_STATS_SCHEDULE_TIME="23:15"` (`TIMEZONE=Europe/Warsaw`) or on-demand via `--generate-daily-report`.
  - Aggregates `delay_snapshots` for the local `operating_date` (on-time defined as `effective_delay_minutes <= 5`, configurable) with optional 1-call `/operations/statistics` enrichment.
  - Outputs locally to `DAILY_STATS_OUTPUT_DIR/YYYY-MM-DD/` (`./output/daily_stats/YYYY-MM-DD/`) with **zero X/Twitter OAuth integration**:
    1. `tweet.txt`: `<= 280` characters (UTF-8) summarizing punctuality %, tracked runs, worst delayed route, and hashtags.
    2. `summary_card.png`: `1200x675` RGB PNG rendered locally with `Pillow` (no headless browser required in Docker), displaying dark-slate/rail-amber KPI cards (On-Time %, Tracked Runs, Mean Delay, Max Delay), top-3 delayed routes horizontal bars, `Generated UTC` footer, and daily quota usage (`X/900`).
    3. `stats.json`: Machine-readable summary for unit test assertions and verification.

---

## 3. Database Schema (SQLite MVP + PostgreSQL Notes)

### 3.1 SQLite WAL Configuration & Complete DDL

Startup `PRAGMA`s executed per connection (`storage.py` MUST open `sqlite3` connections with `isolation_level=None`, or Python 3.12+ `autocommit=True`, whenever issuing explicit `BEGIN IMMEDIATE;` transactions):
```sql
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
PRAGMA foreign_keys = ON;
PRAGMA temp_store = MEMORY;
```

All timestamps (`created_at`, `updated_at`, `recorded_at`, `sent_at`, `cooldown_until`) are persisted in UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`). Local railway `operating_date` uses `YYYY-MM-DD` in `Europe/Warsaw`.

```sql
-- 1. Tracked trains/routes (idempotently synced from config.yaml on startup)
CREATE TABLE IF NOT EXISTS tracked_routes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    route_key       TEXT NOT NULL UNIQUE,          -- e.g. 'WAW-KRK-IC1300'
    train_number    TEXT NOT NULL,                 -- e.g. 'IC 1300'
    carrier_code    TEXT,                          -- optional PLK carriersInclude code, e.g. 'IC'
    station_id      TEXT NOT NULL,                 -- PKP PLK station ID for ?stations= filter
    station_name    TEXT NOT NULL,                 -- Human-readable label
    schedule_id     TEXT,                          -- Abstract/placeholder route ref
    order_id        TEXT,                          -- Abstract/placeholder order ref
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

-- 2. Historical delay observations per tracked route, operating day, and dataVersion
CREATE TABLE IF NOT EXISTS delay_snapshots (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id                  INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
    operating_date            TEXT NOT NULL,       -- YYYY-MM-DD (Europe/Warsaw)
    schedule_id               TEXT,
    order_id                  TEXT,
    data_version              TEXT NOT NULL,       -- API dataVersion GUID or demo fixture version
    train_status              TEXT NOT NULL CHECK (train_status IN ('Scheduled', 'Running', 'Completed', 'Cancelled')),
    planned_arrival           TEXT,                -- UTC ISO-8601 (converted from Europe/Warsaw)
    actual_arrival            TEXT,
    arrival_delay_minutes     INTEGER NOT NULL DEFAULT 0 CHECK (arrival_delay_minutes >= -120),
    planned_departure         TEXT,
    actual_departure          TEXT,
    departure_delay_minutes   INTEGER NOT NULL DEFAULT 0 CHECK (departure_delay_minutes >= -120),
    effective_delay_minutes   INTEGER NOT NULL,    -- max(arrival_delay_minutes, departure_delay_minutes)
    recorded_at               TEXT NOT NULL,       -- UTC ISO-8601
    UNIQUE (route_id, operating_date, data_version)
);

CREATE INDEX IF NOT EXISTS idx_delay_snapshots_date_route
    ON delay_snapshots (operating_date, route_id, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_delay_snapshots_recorded_at
    ON delay_snapshots (recorded_at DESC);

-- 3. Deduplicated alert log with persisted cooldown (survives restarts)
CREATE TABLE IF NOT EXISTS sent_alerts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id                INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
    operating_date          TEXT NOT NULL,         -- YYYY-MM-DD
    alert_type              TEXT NOT NULL CHECK (alert_type IN ('delay', 'cancellation')),
    dedup_key               TEXT NOT NULL UNIQUE,  -- Belt-and-suspenders guard; AlertEngine checks cooldown_until > now_utc first
    threshold_minutes       INTEGER NOT NULL,
    observed_delay_minutes  INTEGER NOT NULL,
    channel                 TEXT NOT NULL CHECK (channel IN ('console', 'webhook')),
    delivery_status         TEXT NOT NULL CHECK (delivery_status IN ('sent', 'failed')),
    cooldown_until          TEXT NOT NULL,         -- UTC ISO-8601 (sent_at + ALERT_COOLDOWN_MINUTES)
    sent_at                 TEXT NOT NULL
);

-- Primary cooldown check in AlertEngine: SELECT 1 FROM sent_alerts WHERE route_id=? AND operating_date=? AND alert_type=? AND cooldown_until > :now_utc LIMIT 1
CREATE INDEX IF NOT EXISTS idx_sent_alerts_cooldown
    ON sent_alerts (route_id, operating_date, alert_type, cooldown_until DESC);

-- 4. Persisted dual-window quota counters (hour & day tracked simultaneously across restarts)
CREATE TABLE IF NOT EXISTS quota_ledger (
    window_type             TEXT NOT NULL CHECK (window_type IN ('hour', 'day')),
    window_key              TEXT NOT NULL,         -- Offset-qualified hour ('2026-12-17T14Z' for UTC default, or '2026-10-25T02+02:00'/'2026-10-25T02+01:00' for non-UTC) or '2026-12-17' (day) in QUOTA_TIMEZONE
    requests_total          INTEGER NOT NULL DEFAULT 0 CHECK (requests_total >= 0),
    requests_version_check  INTEGER NOT NULL DEFAULT 0 CHECK (requests_version_check >= 0),
    requests_delta_fetch    INTEGER NOT NULL DEFAULT 0 CHECK (requests_delta_fetch >= 0),
    requests_retry          INTEGER NOT NULL DEFAULT 0 CHECK (requests_retry >= 0),
    requests_failed         INTEGER NOT NULL DEFAULT 0 CHECK (requests_failed >= 0),
    updated_at              TEXT NOT NULL,
    PRIMARY KEY (window_type, window_key)
);

-- 5. Poller cursor & mode state persisted across restarts
CREATE TABLE IF NOT EXISTS poller_state (
    state_key   TEXT PRIMARY KEY,                  -- e.g. 'last_data_version', 'polling_mode'
    state_value TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
```

> **Route Identifier Mapping:** `storage.py` maps `config.yaml` `tracked_routes[].route_id` (string key, e.g. `"WAW-KRK-IC1300"`) to SQLite `tracked_routes.route_key`. The surrogate integer primary key `tracked_routes.id` serves as the `route_id` foreign key in `delay_snapshots` and `sent_alerts`.

### 3.2 Atomic Quota Acquisition SQL (Pre-Socket Send)

Before any HTTP call is sent, a single `BEGIN IMMEDIATE` SQLite transaction (executed on a connection opened with `isolation_level=None` or Python 3.12+ `autocommit=True` so implicit driver transactions do not raise `OperationalError`) atomically checks both `hour` and `day` rows and increments `requests_total` (plus the purpose counter):

```sql
-- Executed inside BEGIN IMMEDIATE ... COMMIT for both ('hour', :hour_key) and ('day', :day_key)
INSERT INTO quota_ledger (
    window_type, window_key, requests_total,
    requests_version_check, requests_delta_fetch, requests_retry, requests_failed, updated_at
) VALUES (
    :window_type, :window_key, 1,
    :inc_version, :inc_delta, :inc_retry, 0, :now_utc
)
ON CONFLICT (window_type, window_key) DO UPDATE SET
    requests_total         = quota_ledger.requests_total + 1,
    requests_version_check = quota_ledger.requests_version_check + excluded.requests_version_check,
    requests_delta_fetch   = quota_ledger.requests_delta_fetch + excluded.requests_delta_fetch,
    requests_retry         = quota_ledger.requests_retry + excluded.requests_retry,
    updated_at             = excluded.updated_at
WHERE quota_ledger.requests_total < :effective_cap;
```

If `cursor.rowcount == 0` for either window (or a non-retry call would leave fewer than `remaining_retry_reserve` requests in the daily window), the transaction rolls back cleanly and `QuotaBudgeter` denies the call before any network I/O occurs. Failed outcomes subsequently increment `requests_failed` via `UPDATE quota_ledger`. Because SQLite evaluates `WHERE` only on `ON CONFLICT DO UPDATE` (not on the initial `INSERT`), Pydantic config validation MUST assert `effective_hourly_cap >= 1` and `effective_daily_cap >= 1`.

### 3.3 PostgreSQL Compatibility Notes

| Concern | SQLite MVP | PostgreSQL (`>= 14`) Migration |
|---|---|---|
| Primary Keys | `INTEGER PRIMARY KEY AUTOINCREMENT` | `BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` |
| Timestamps & Dates | `TEXT` (UTC ISO-8601 / `YYYY-MM-DD`) | `TIMESTAMPTZ NOT NULL` and `DATE NOT NULL` |
| Booleans | `INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` | `BOOLEAN NOT NULL DEFAULT TRUE` |
| Atomic Quota Upsert | `BEGIN IMMEDIATE` + `INSERT ... ON CONFLICT ... WHERE ...` | `INSERT ... ON CONFLICT (window_type, window_key) DO UPDATE ... WHERE quota_ledger.requests_total < :effective_cap RETURNING requests_total` |
| Driver & Startup | `sqlite3` / `aiosqlite` + `PRAGMA journal_mode=WAL` | `psycopg` v3 (`psycopg[binary]`) / `asyncpg`; omit SQLite `PRAGMA` calls in `StorageProtocol` adapter |

---

## 4. Configuration & Environment Specification

### 4.1 Resolution Precedence
1. **CLI flags** (`--demo`, `--config ./path.yaml`, `--once`, `--check-config`, `--generate-daily-report`)
2. **Environment variables & `.env`** (loaded via `pydantic-settings` `BaseSettings`, `env_file=".env"`, `env_file_encoding="utf-8"`)
3. **`config.yaml`** (loaded via `yaml.safe_load`, validated with Pydantic `extra="forbid"`)
4. **Pydantic model defaults**

### 4.2 Environment Variables Specification (`.env.example` & Runtime Settings)

| Variable | Type & Constraints | Default (`.env.example`) | Required | Purpose |
|---|---|---|---|---|
| `DEMO_MODE` | `bool` (`true`/`false`) | `true` (`false` in Pydantic prod default) | No | Uses `MockPlkApiClient` + `FIXTURES_DIR` (zero network calls) |
| `CONFIG_FILE` | `Path` (`.yaml`/`.yml`, must exist) | `./config.yaml` | No | Path to tracked routes & schedule YAML |
| `PLK_API_BASE_URL` | `AnyHttpUrl` (`https://` when `DEMO_MODE=false`) | `https://pdp-api.plk-sa.pl/api/v1` | No | PKP PLK API v1 base URL |
| `PLK_API_KEY` | `SecretStr` (min len `16` in live mode; rejects placeholders) | `""` (empty in `.env.example`) | If `DEMO_MODE=false` | Sent via `X-API-Key` header; never logged |
| `PLK_API_AUTH_HEADER` | `Literal["X-API-Key","Authorization","Ocp-Apim-Subscription-Key"]` | `X-API-Key` | No | Outbound auth header name |
| `PLK_RATE_LIMIT_PER_HOUR` | `int` (`1..10000`) | `100` | No | Hard hourly quota limit (Basic tier) |
| `PLK_RATE_LIMIT_PER_DAY` | `int` (`1..100000`, `>= PER_HOUR`) | `1000` | No | Hard daily quota limit (Basic tier) |
| `PLK_SAFETY_MARGIN_PERCENT` | `int` (`0..50`; model validator asserts `effective_hourly_cap >= 1` and `effective_daily_cap >= 1`) | `10` | No | Buffer (`10` -> `90/h`, `900/day` effective caps; prevents `floor(...) == 0` SQL bypass) |
| `POLL_INTERVAL_PEAK_SECONDS` | `int` (`30..3600`) | `90` | No | Poll cadence during peak window |
| `POLL_INTERVAL_IDLE_SECONDS` | `int` (`60..86400`, `>= PEAK`) | `300` | No | Poll cadence during overnight/idle window |
| `CACHE_TTL_SECONDS` | `int` (`10..3600`) | `60` | No | Freshness TTL before `stale-if-error` applies |
| `HTTP_CONNECT_TIMEOUT_SECONDS` | `float` (`1.0..30.0`) | `5.0` | No | TCP/TLS connect timeout |
| `HTTP_READ_TIMEOUT_SECONDS` | `float` (`1.0..60.0`) | `10.0` | No | Socket read timeout |
| `MAX_RETRIES` | `int` (`0..5`) | `2` | No | Bounded retries on 429/5xx/timeout (each counts toward quota) |
| `RETRY_BACKOFF_BASE_SECONDS` | `float` (`0.5..30.0`) | `2.0` | No | Full-jitter backoff base (`base * 2**attempt`) |
| `RETRY_BACKOFF_CAP_SECONDS` | `float` (`5.0..300.0`, `>= BASE`) | `60.0` | No | Maximum computed backoff cap |
| `RETRY_AFTER_MAX_SECONDS` | `int` (`60..3600`) | `900` | No | Upper clamp for untrusted `Retry-After` headers |
| `PEAK_WINDOW_START_HOUR` | `int` (`0..23`) | `6` | No | Local `TIMEZONE` hour peak starts (inclusive) |
| `PEAK_WINDOW_END_HOUR` | `int` (`0..23`, `!= START`) | `22` | No | Local `TIMEZONE` hour peak ends (exclusive -> `16h` peak) |
| `TIMEZONE` | `str` (valid IANA `ZoneInfo`) | `Europe/Warsaw` | No | Peak/idle schedule, `operating_date`, and `23:15` report TZ |
| `QUOTA_TIMEZONE` | `str` (valid IANA `ZoneInfo`; `UTC` strongly recommended) | `UTC` | No | Window key & pacing-reset timezone for `quota_ledger` (`YYYY-MM-DDTHHZ` or `YYYY-MM-DDTHH±HH:MM` hour; `YYYY-MM-DD` day) |
| `ALERT_DELAY_THRESHOLD_MINUTES` | `int` (`1..720`) | `15` | No | Delay threshold (or cancellation) triggering alert |
| `ALERT_COOLDOWN_MINUTES` | `int` (`5..1440`) | `60` | No | Persisted deduplication cooldown per route/day/alert_type |
| `ALERT_WEBHOOK_URL` | `SecretStr \| None` (`""`/whitespace normalized to `None`; else `https://` + SSRF check) | `""` | No | Optional JSON webhook; console logging always active |
| `FIXTURES_DIR` | `Path` (must exist if `DEMO_MODE=true`) | `./fixtures` | No | Directory holding the 9 anonymized JSON fixtures |
| `DATABASE_URL` | `str` (`sqlite:///...` or `postgresql+psycopg://...`) | `sqlite:///./data/monitor.db` | No | Persistence store (WAL enabled for SQLite) |
| `LOG_LEVEL` | `Literal["DEBUG","INFO","WARNING","ERROR","CRITICAL"]` | `INFO` | No | Root logger threshold |
| `LOG_FORMAT` | `Literal["json","console"]` | `json` | No | Log serializer format |
| `API_HOST` | `str` (IPv4/IPv6/hostname) | `127.0.0.1` (`0.0.0.0` in Docker) | No | FastAPI bind address |
| `API_PORT` | `int` (`1024..65535`) | `8000` | No | FastAPI/Uvicorn port (run with `--workers 1` for Single Poller + `InMemoryTTLCache`) |
| `API_DOCS_ENABLED` | `bool` | `false` | No | Exposes `/docs` & `/openapi.json` only when `true` |
| `DAILY_STATS_OUTPUT_DIR` | `Path` | `./output/daily_stats` | No | Output root for `YYYY-MM-DD/{summary_card.png,tweet.txt,stats.json}` |
| `DAILY_STATS_SCHEDULE_TIME` | `str` (`\A([01][0-9]\|2[0-3]):[0-5][0-9]\Z`, `re.ASCII` + `re.fullmatch`) | `23:15` | No | Daily summary generation time in `TIMEZONE` |

### 4.3 Concrete `.env.example` Template

```dotenv
# === Mode & Config ===
DEMO_MODE=true
CONFIG_FILE=./config.yaml
FIXTURES_DIR=./fixtures

# === PKP PLK API (Required only when DEMO_MODE=false) ===
PLK_API_BASE_URL=https://pdp-api.plk-sa.pl/api/v1
PLK_API_KEY=
PLK_API_AUTH_HEADER=X-API-Key

# === Dual-Window Quota & Polling ===
PLK_RATE_LIMIT_PER_HOUR=100
PLK_RATE_LIMIT_PER_DAY=1000
PLK_SAFETY_MARGIN_PERCENT=10
QUOTA_TIMEZONE=UTC
PEAK_WINDOW_START_HOUR=6
PEAK_WINDOW_END_HOUR=22
TIMEZONE=Europe/Warsaw
POLL_INTERVAL_PEAK_SECONDS=90
POLL_INTERVAL_IDLE_SECONDS=300
CACHE_TTL_SECONDS=60

# === HTTP Resilience ===
HTTP_CONNECT_TIMEOUT_SECONDS=5.0
HTTP_READ_TIMEOUT_SECONDS=10.0
MAX_RETRIES=2
RETRY_BACKOFF_BASE_SECONDS=2.0
RETRY_BACKOFF_CAP_SECONDS=60.0
RETRY_AFTER_MAX_SECONDS=900

# === Alerts, Storage, Logging & HTTP API ===
ALERT_DELAY_THRESHOLD_MINUTES=15
ALERT_COOLDOWN_MINUTES=60
ALERT_WEBHOOK_URL=
DATABASE_URL=sqlite:///./data/monitor.db
LOG_LEVEL=INFO
LOG_FORMAT=json
API_HOST=127.0.0.1
API_PORT=8000
API_DOCS_ENABLED=false

# === Daily Twitter Card Output (Local only; no X OAuth) ===
DAILY_STATS_OUTPUT_DIR=./output/daily_stats
DAILY_STATS_SCHEDULE_TIME=23:15
```

### 4.4 Concrete `config.yaml` Specification

```yaml
app:
  timezone: "Europe/Warsaw"
  quota_timezone: "UTC"
  demo_mode: false
  fixtures_dir: "./fixtures"

plk_api:
  base_url: "https://pdp-api.plk-sa.pl/api/v1"
  auth_header: "X-API-Key"
  rate_limit_per_hour: 100
  rate_limit_per_day: 1000
  safety_margin_percent: 10
  connect_timeout_seconds: 5.0
  read_timeout_seconds: 10.0
  max_retries: 2
  retry_backoff_base_seconds: 2.0
  retry_backoff_cap_seconds: 60.0
  retry_after_max_seconds: 900

polling:
  peak_window_start_hour: 6
  peak_window_end_hour: 22
  peak_interval_seconds: 90
  idle_interval_seconds: 300
  cache_ttl_seconds: 60
  churn_switch_threshold: 0.50
  delta_reserve_floor: 15
  retry_reserve_daily: 44

alerts:
  delay_threshold_minutes: 15
  cooldown_minutes: 60
  alert_on_cancellation: true

daily_report:
  output_dir: "./output/daily_stats"
  schedule_time: "23:15"
  on_time_threshold_minutes: 5

tracked_routes:
  # NOTE: station_id=33506 ("Warszawa Zachodnia") is verified against live GET /api/v1/dictionaries/stations.
  # NOTE: station_id 13900 & 53000 remain Abstract/Placeholder demo IDs aligned with fixtures/operations_*.json for --demo (resolve live IDs via GET /api/v1/dictionaries/stations before production use).
  # NOTE: schedule_id and order_id remain Abstract/Placeholder correlation fields; train_number & carrier_code also serve as local metadata fallbacks when omitted in live /api/v1/operations responses.
  # station_id & carrier_code map directly to verified /api/v1/operations?stations=...&carriersInclude=...
  # storage.py maps config route_id -> SQLite tracked_routes.route_key (surrogate tracked_routes.id is route_id FK)
  # Validated (Python re.fullmatch, re.ASCII): route_id \A[A-Za-z0-9_-]{1,32}\Z, train_number (strip(" ") then \A(?=\S)[A-Za-z0-9 _-]{1,24}\Z), station_id \A[A-Za-z0-9_-]{1,32}\Z, schedule_id \A[A-Za-z0-9_-]{1,64}\Z, order_id \A[A-Za-z0-9_-]{1,16}\Z
  - route_id: "WAW-KRK-IC1300"
    train_number: "IC 1300"
    carrier_code: "IC"
    station_id: "33506"               # Verified via GET /api/v1/dictionaries/stations
    station_name: "Warszawa Zachodnia"
    schedule_id: "SYNTH_2026_1300"    # Abstract/placeholder contract field
    order_id: "1"                     # Abstract/placeholder contract field
  - route_id: "GDN-WAW-EIP3500"
    train_number: "EIP 3500"
    carrier_code: "IC"
    station_id: "13900"               # Abstract/placeholder demo fixture ID; resolve live ID via /dictionaries/stations
    station_name: "Gdansk Glowny (Demo)"
    schedule_id: "SYNTH_2026_3500"    # Abstract/placeholder contract field
    order_id: "1"                     # Abstract/placeholder contract field
  - route_id: "POZ-WRO-TLK53102"
    train_number: "TLK 53102"
    carrier_code: "IC"
    station_id: "53000"               # Abstract/placeholder demo fixture ID; resolve live ID via /dictionaries/stations
    station_name: "Poznan Glowny (Demo)"
    schedule_id: "SYNTH_2026_53102"   # Abstract/placeholder contract field
    order_id: "1"                     # Abstract/placeholder contract field
```

---

## 5. Security Checklist, Keyless Demo Mode & Verification Gates

### 5.1 AppSec Controls (R3)

1. **Fail-Fast Secret Handling**:
   - `PLK_API_KEY` and `ALERT_WEBHOOK_URL` stored exclusively as `pydantic.SecretStr`; never passed via CLI arguments, URLs, or fixtures.
   - `validate_runtime_secrets()`: when `DEMO_MODE=false`, an empty, whitespace, `< 16`-char, or placeholder (`changeme`, `your_api_key_here`, `replace_me`, `demo`, `test`) `PLK_API_KEY` exits immediately with **exit code `2`** and zero secret echo.
2. **`.gitignore` Hygiene**:
   - Must ignore `.env`, `.env.*` (with `!.env.example`), `*.db`, `*.sqlite`, `*.sqlite3`, `*.db-wal`, `*.db-shm`, `data/`, `output/`, `logs/`, `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `.venv/`.
3. **Logging Sanitization (`RedactingFilter`)**:
   - Attached to root logger (and all active handlers, including `uvicorn`, `uvicorn.error`, `uvicorn.access` when not using `log_config=None`); `httpx` and `httpcore` loggers forced to `WARNING` in production.
   - Recursive case-insensitive dict-key redaction on `record.args` (and structured extras) for `{"authorization", "proxy-authorization", "x-api-key", "ocp-apim-subscription-key", "x-auth-token", "cookie", "set-cookie", "webhook_url", "plk_api_key", "api_key", "access_token", "secret"}` -> `"[REDACTED]"`, then renders `record.getMessage()` and redacts the formatted string (clearing `record.args = None` so `%-format` secret args cannot bypass regexes).
   - Exact ReDoS-safe regexes (`re.IGNORECASE`, applied in order; `SECRET_KEYS = authorization|proxy-authorization|x-api-key|ocp-apim-subscription-key|x-auth-token|cookie|set-cookie|webhook_url|plk_api_key|api_key|access_token|secret`):
     1. Double-quoted JSON/dict key-values: `(?P<prefix>(["'])(?:<SECRET_KEYS>)\2\s*[:=]\s*)"(?:\\.|[^"\\\r\n])*"` -> `\g<prefix>"[REDACTED]"`
     2. Single-quoted JSON/dict key-values: `(?P<prefix>(["'])(?:<SECRET_KEYS>)\2\s*[:=]\s*)'(?:\\.|[^'\\\r\n])*'` -> `\g<prefix>'[REDACTED]'`
     3. Unquoted `Cookie`/`Set-Cookie` headers: `(?<![A-Za-z0-9_-])(?P<prefix>(?:cookie|set-cookie)\s*[:=]\s*)(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^"'\r\n{}]+)` -> `\g<prefix>[REDACTED]`
     4. Unquoted `webhook_url`: `(?<![A-Za-z0-9_-])(?P<prefix>webhook_url\s*[:=]\s*)(?!\[REDACTED\])(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|https?://[^\s"'<>)}\]]+|[^\s"',;}\]]+)` -> `\g<prefix>[REDACTED]`
     5. Unquoted header/config assignments (non-cookie): `(?<![A-Za-z0-9_-])(?P<prefix>(?:<NON_COOKIE_KEYS>)\s*[:=]\s*)(?:(?:Bearer|ApiKey|Basic)\s+)?(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[A-Za-z0-9._~+/=-]+)` -> `\g<prefix>[REDACTED]`
     6. Standalone `Bearer`/`ApiKey` tokens: `(?<![A-Za-z0-9_-])(?P<scheme>Bearer|ApiKey)\s+(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[A-Za-z0-9._~+/=-]+)` -> `\g<scheme> [REDACTED]`
     7. Query-string secret params (anchored on `[?&]` so `route_key=WAW-KRK-IC1300` is never mangled): `(?P<prefix>[?&](?:api_key|apikey|token|key|subscription-key|access_token|secret)=)[^&\s"'#]+` -> `\g<prefix>[REDACTED]`
4. **Strict TLS `>= 1.2`**:
   - `ssl.create_default_context()` with `minimum_version = ssl.TLSVersion.TLSv1_2`, `verify_mode = ssl.CERT_REQUIRED`, `check_hostname = True`. Zero `verify=False` or `CERT_NONE` anywhere in `src/`.
5. **Input Validation & Webhook SSRF Guard**:
   - Strict ASCII `re.fullmatch` validation (enforced via Pydantic `@field_validator` / FastAPI `AfterValidator` using `re.compile(..., re.ASCII)`, NOT raw Rust-regex `Field(pattern=...)`, because Pydantic v2's default Rust regex engine rejects `\Z` and lookahead `(?=\S)`; if `Query(pattern=...)` is added for OpenAPI docs, pair `^[A-Za-z0-9_-]{1,32}$` with `AfterValidator(re.fullmatch)`): `DAILY_STATS_SCHEDULE_TIME` (`\A([01][0-9]|2[0-3]):[0-5][0-9]\Z`), `route_id` / `station_id` / `/status` `route_id` (`\A[A-Za-z0-9_-]{1,32}\Z`), `train_number` (`val.strip(" ")` then `\A(?=\S)[A-Za-z0-9 _-]{1,24}\Z` so `\n`/`\r`/`\t` are rejected), `schedule_id` (`\A[A-Za-z0-9_-]{1,64}\Z`), `order_id` (`\A[A-Za-z0-9_-]{1,16}\Z`), plus `/status` `limit` (`1..200`, default `50`) and `offset` (`0..10000`, default `0`). Valid-format unknown `route_id` on `/status` returns `200` with `routes: []` (when cache is initialized).
   - `ALERT_WEBHOOK_URL`: `mode="before"` validator normalizes empty/whitespace strings (`""`, `"   "`) to `None`; when configured, requires `https://` without embedded credentials (`username`/`password` rejected), resolves all targets via `socket.getaddrinfo()`, rejects **any** IPv4-mapped IPv6 (`isinstance(ip, IPv6Address) and ip.ipv4_mapped is not None`, e.g., `::ffff:127.0.0.1`) and any non-global/unsafe IP (`not ip.is_global`, private, loopback, link-local `169.254.0.0/16`, CGNAT `100.64.0.0/10`, multicast, reserved, unspecified, `::1`, `fe80::/10`, `fc00::/7`), and pins the validated IP literal (`https://{pinned_ip}:{port}{path}` with `Host` header and `extensions={"sni_hostname": hostname}`) on `httpx.AsyncClient(follow_redirects=False, timeout=5.0)` to prevent DNS-rebinding TOCTOU while keeping strict TLS `check_hostname=True`.
6. **Safe Error Responses & API Runtime Hardening (`/status` & `/health`)**:
   - Unhandled errors log stack trace + generated `request_id` server-side and return HTTP `500` with `{"error": "internal_server_error", "request_id": "<uuid4>"}` only (no tracebacks, file paths, SQL, or upstream headers).
   - `/health` executes `SELECT 1` and returns `200` (`status: "ok"|"degraded"`) or `503` (`{"status": "unhealthy", "db": "error"}`).
   - `API_DOCS_ENABLED=false` disables `/docs`, `/redoc`, and `/openapi.json` (`docs_url=None, redoc_url=None, openapi_url=None`); FastAPI/Uvicorn MUST run with `--workers 1`, `--no-server-header`, and `log_config=None` (or explicit `RedactingFilter` on `uvicorn*` loggers).
7. **CI/CD Secret Scanning**:
   - `.gitleaks.toml` extends default Gitleaks rules (`[extend] useDefault = true`) with a RE2-compatible, key-anchored custom `[[rules]]` (`id = "pkp-plk-api-key"`, `secretGroup = 1`, `keywords = ["x-api-key", "plk_api_key", "ocp-apim-subscription-key", "authorization", "api_key", "api-key", "apikey"]`), `[rules.allowlist]` for documented placeholders (`your_api_key_here`, `changeme`, `replace_me`, `example`), and global `[allowlist]` paths (`^\.env\.example$`, `^BLUEPRINT\.md$`, `^tests/`). It runs in `.github/workflows/ci.yml` (`fetch-depth: 0`, `gitleaks/gitleaks-action@v2`) alongside `lint-type-test` and `docker-build-check`.
8. **Non-Root Read-Only Container (`Dockerfile` & `docker-compose.yml`)**:
   - `Dockerfile` (`python:3.12-slim` multi-stage): creates `10001:10001` (`--no-create-home`, `/usr/sbin/nologin`), explicitly runs `mkdir -p /app/data /app/output && chown -R 10001:10001 /app/data /app/output` **before** `USER 10001:10001` (so Docker initializes empty named volumes with `10001:10001` ownership), sets `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TMPDIR=/tmp`, defines `HEALTHCHECK` via stdlib `urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=3)` (no `curl` package needed), and launches `uvicorn` with `--workers 1 --no-server-header`.
   - `docker-compose.yml`: enforces `read_only: true`, `cap_drop: ["ALL"]`, `security_opt: ["no-new-privileges:true"]`, `tmpfs: ["/tmp:noexec,nosuid,nodev,size=64m"]` (supporting Python `tempfile`, Pillow image buffers, and transient temp I/O), named volumes `plk_data:/app/data` (SQLite `monitor.db`, `-wal`, `-shm`) and `plk_output:/app/output` (daily PNG/tweet/JSON artifacts), Docker env overrides (`API_HOST=0.0.0.0`, `DATABASE_URL=sqlite:////app/data/monitor.db`, `DAILY_STATS_OUTPUT_DIR=/app/output/daily_stats`, `CONFIG_FILE=/app/config.yaml`, `FIXTURES_DIR=/app/fixtures`, `TMPDIR=/tmp`), and `profiles: ["demo"]`.

### 5.2 Keyless `--demo` Mode & Anonymized `fixtures/` Specification

> **Contract Alignment Notice:** `fixtures/data_version_v1.json`, `fixtures/data_version_v2.json`, `fixtures/operations_normal.json`, `fixtures/operations_delayed.json`, `fixtures/operations_empty_delta.json`, and `fixtures/operations_statistics.json` align with the verified `/swagger/v1/swagger.json` schemas (`DataVersionResponse`, nested `trains[]`/`stations[]` `/operations`, and `OperationStatisticsDto`). Station IDs `13900` (`Gdansk Glowny (Demo)`), `53000` (`Poznan Glowny (Demo)`), and `error_410.json`/`error_429.json`/`error_503.json` remain synthetic offline demo/test fixtures.

| Fixture File | Simulated Scenario | Key Characteristics |
|---|---|---|
| `fixtures/data_version_v1.json` | Initial version check | `{"dataVersion": "11111111-1111-4111-8111-111111111101", "schedulesVersion": "...", "operationsVersion": "...", "timestamp": "2026-12-17T08:00:00Z"}` |
| `fixtures/data_version_v2.json` | Bumped version | `{"dataVersion": "22222222-2222-4222-8222-222222222102", ...}` |
| `fixtures/operations_normal.json` | Normal on-time runs | Nested `trains[]` -> `stations[]` (`33506` Warszawa Zachodnia `+1m`, `13900` `0m`, `53000` `+3m`) |
| `fixtures/operations_delayed.json` | Threshold breach + cancel | Nested `trains[]` -> `stations[]` (`33506` `+22m`, `13900` `+4m`, `53000` `trainStatus: "X"` / `isCancelled: true`) |
| `fixtures/operations_empty_delta.json` | Empty delta (`?since=`) | `dataVersion`, `trains: []`, `removedTrains: []` |
| `fixtures/operations_statistics.json` | Daily network summary | `OperationStatisticsDto` counts (`totalTrains: 4200`, `notStarted: 120`, `inProgress: 270`, `completed: 3780`, `cancelled: 25`, `partialCancelled: 5`) |
| `fixtures/error_410.json` | Expired `since` cursor | HTTP `410 Gone` (`{"error": "cursor_expired"}`) -> triggers cursor reset + baseline fetch |
| `fixtures/error_429.json` | Upstream rate limit | HTTP `429`, `Retry-After` (`{"error": "rate_limit_exceeded"}`) |
| `fixtures/error_503.json` | Transient server error | HTTP `503`, `{"error": "service_unavailable"}` -> triggers bounded retry & `stale-if-error` |

Running `python -m plk_monitor --demo --once --generate-daily-report` (or `docker compose --profile demo up --build`) activates `MockPlkApiClient` while executing the **real** `DualWindowBudgeter`, `AdaptiveScheduler`, `InMemoryTTLCache`, SQLite repository, `AlertEngine`, FastAPI endpoints, and `DailyReportGenerator` without any API key.

### 5.3 13-Module Offline Test Matrix (`pytest` + `respx`, 124 Tests)

1. `tests/unit/test_rate_limiter.py` — `90/h` & `900/day` enforcement, retry reserve isolation, pre-send counting, restart persistence.
2. `tests/unit/test_scheduler.py` — `90s` peak (`06:00–21:59`) / `300s` idle (`22:00–05:59`), `Europe/Warsaw` DST, `736` base ticks, Two-Call <-> Single-Call switch & dynamic pacing.
3. `tests/unit/test_http_retry.py` — `MAX_RETRIES=2`, clamped `Retry-After` (`1..900s`), RFC 7231 HTTP-date & malformed header fallback, `5xx` full-jitter backoff, `410 Gone` resync, fail-fast `401/403`.
4. `tests/unit/test_cache_stale.py` — `CACHE_TTL_SECONDS=60` freshness, `stale-if-error` preserving `last_updated`, cold-start unavailable state.
5. `tests/unit/test_alert_dedup.py` — `delay >= 15` & cancellation triggers, `ALERT_COOLDOWN_MINUTES=60` persisted across restarts.
6. `tests/unit/test_security_redaction.py` — `RedactingFilter` on `X-API-Key`, `Authorization`, `Ocp-Apim-Subscription-Key`, `Cookie`, `?api_key=`; TLS `>= 1.2` & zero `verify=False` AST check.
7. `tests/unit/test_config_validation.py` — CLI > Env > YAML > Defaults precedence, `DEMO_MODE=false` + blank/placeholder key exit `2`, regex/bounds errors.
8. `tests/unit/test_ssrf_guard.py` — Rejects `http://`, embedded credentials, `127.0.0.1`, `10.0.0.0/8`, `169.254.169.254`, `::1`, `::ffff:127.0.0.1`, non-global IPs, and redirects; verifies IP pinning + `sni_hostname`.
9. `tests/unit/test_api_contract.py` — `DataVersionResponse` (`.NET` 7-digit fractional timestamp, bare string, `X-Data-Version` header), nested & shortened `/operations` DTOs, `OperationStatisticsDto`, `MockPlkApiClient`.
10. `tests/unit/test_daily_report.py` — Punctuality math, `<= 280`-char `tweet.txt`, `1200x675` valid PNG, `stats.json`.
11. `tests/integration/test_poller_e2e.py` — Full poller + budgeter + SQLite + cache under `429` burst, `5xx` fallback, `91st`/`901st` quota exhaustion (0 HTTP calls), and restart recovery.
12. `tests/integration/test_api_status_health.py` — `/status` fresh vs `stale-if-error` vs cold-start `503`, query param validation (`422` on trailing `\n`, `200` empty list on unknown valid `route_id`), safe `500` JSON, `/health` DB failure `503`.
13. `tests/integration/test_demo_cli.py` — `--demo --once --generate-daily-report` end-to-end DB + Twitter artifacts, `--check-config` exit `2`, ASGI lifespan startup.

### 5.4 Pre-First-Push Verification Gates (`G1`–`G11`)

| Gate | Command / Check | Binary Pass Criteria |
|---|---|---|
| **G1** | `gitleaks detect --source . --config .gitleaks.toml --verbose` | Exit `0`, `0 leaks found` |
| **G2** | `git check-ignore -v .env data/test.db output/x.png` & inspect `.env.example` | All 3 paths ignored; `PLK_API_KEY=` blank |
| **G3** | `DEMO_MODE=false PLK_API_KEY=changeme python -m plk_monitor --check-config` | Exit `2`; stderr shows safe error without echoing key |
| **G4** | `pytest tests/unit/test_security_redaction.py -v` | 100% pass; all secret headers/params replaced with `[REDACTED]` |
| **G5** | `pytest tests/unit/test_security_redaction.py -k tls -v` & no `verify=False`/`CERT_NONE` in `src/` | TLS `>= 1.2`, `CERT_REQUIRED`; `0` prohibited matches |
| **G6** | `pytest tests/unit/test_config_validation.py tests/unit/test_ssrf_guard.py -v` | Invalid IDs, `http://`, and private/metadata IPs rejected |
| **G7** | `pytest tests/integration/test_api_status_health.py -v` | Forced `500` returns only `error` + `request_id` |
| **G8** | `pytest tests/unit/test_http_retry.py -v` | Retries `<= 2`, `Retry-After <= 900s`, every attempt billed to quota |
| **G9** | `pytest tests/integration/test_poller_e2e.py -k "quota_exhaustion or restart" -v` | `0` HTTP calls at `90/h` or `900/day`; `/status` serves `stale: true`; ledger persists |
| **G10** | `docker build -t plk-monitor:local . && docker run --rm --entrypoint id plk-monitor:local -u && docker compose --profile demo up -d && docker compose --profile demo exec -T plk-monitor python -m plk_monitor --demo --once --generate-daily-report` | UID is `10001`; healthcheck reaches `healthy`; `/status` returns `200`; SQLite WAL (`monitor.db`, `-wal`/`-shm`) and `summary_card.png` succeed under `read_only: true` |
| **G11** | `ruff check . && ruff format --check . && mypy src/ && git status` | Zero lint/type errors; no `.env`, `*.db`, or `output/` tracked |

---

## 6. Weekend Execution Roadmap (Completed MVP Scope)

### Friday Evening (2.5–3 h) — Bootstrap, Security Scaffolding & Contracts (`DONE`)
1. **Repo & Hygiene Setup**: Initialized repo, `pyproject.toml`, `.gitignore`, `.env.example`, `.gitleaks.toml`, `.github/workflows/ci.yml`, `config.yaml`, and `src/plk_monitor/` package structure.
2. **Config, Redacting Logger & Fixtures**: Implemented Pydantic Settings precedence, `validate_runtime_secrets()` (exit `2`), `RedactingFilter`, strict `SSLContext` factory, and 9 anonymized `fixtures/*.json` files.
3. **SQLite WAL Repository & Models**: Implemented `models.py` and `storage.py` with the 5-table SQLite WAL DDL (`tracked_routes`, `delay_snapshots`, `sent_alerts`, `quota_ledger`, `poller_state`).

### Saturday (6–7 h) — Quota Engine, Resilient Poller, API & Daily Twitter Card (`DONE`)
1. **Dual-Window Budgeter & Adaptive Scheduler**: Implemented atomic `quota_ledger` (`90/h`, `900/day`, `44` retry reserve), Two-Call <-> Single-Call churn switch, Dynamic Pacing Guard, and `16h peak (90s) / 8h idle (300s)` scheduler (`test_rate_limiter.py`, `test_scheduler.py`).
2. **Single Poller, Retries & TTL/`stale-if-error` Cache**: Implemented `TrainDataProvider` (`LivePlkApiClient` + `MockPlkApiClient`), `httpx` client (`MAX_RETRIES=2`, clamped `Retry-After`, full-jitter backoff, `410` cursor reset), and `InMemoryTTLCache` (`60s`) (`test_http_retry.py`, `test_cache_stale.py`, `test_api_contract.py`).
3. **Alerts, SSRF Guard & FastAPI Endpoints**: Implemented `AlertEngine` (`sent_alerts` 60m cooldown), `ssrf.py` HTTPS webhook guard + IP pinning, safe error handler, `/status`, and `/health` (`test_alert_dedup.py`, `test_ssrf_guard.py`, `test_api_status_health.py`).
4. **Daily Twitter Summary & Pillow Card**: Implemented `23:15 Europe/Warsaw` daily aggregation -> `<= 280`-char `tweet.txt` + `1200x675` `summary_card.png` + `stats.json` (`test_daily_report.py`, `test_poller_e2e.py`, `test_demo_cli.py`).

### Sunday (3–4 h) — Containerization, Docs, Live API Verification & CI (`DONE`)
1. **Docker & Compose Hardening**: Authored multi-stage non-root `Dockerfile` (`mkdir`/`chown 10001:10001 /app/data /app/output` before `USER 10001:10001`, stdlib `urllib.request` `HEALTHCHECK`, `uvicorn --workers 1 --no-server-header`) and `docker-compose.yml` (`read_only: true`, `cap_drop: ALL`, `tmpfs /tmp`, named volumes `plk_data`/`plk_output`, `demo` & `live` profiles).
2. **Live PKP PLK API v1 & Swagger Verification**: Verified `/swagger/v1/swagger.json`, `/api/v1/data-version`, `/api/v1/dictionaries/stations` (`33506` = `Warszawa Zachodnia`), `/api/v1/dictionaries/carriers`, `/api/v1/operations`, `/api/v1/operations/statistics`, and live oneshot CLI report generation.
3. **Gates & CI Verification**: Local `ruff`, `mypy`, `pytest` (`124` tests) and GitHub Actions CI (`lint-type-test`, `secret-scan`, `docker-build-check`) green; see [`STATUS.md`](./STATUS.md) for current gate status and remaining production-onboarding items.
