# Project Status: PKP PLK Train Delay & Punctuality Monitor

- **Last updated:** 2026-12-29
- **Current stage:** **MVP Complete, Audited & Hardened** — `18` source modules in [`src/plk_monitor/`](../src/plk_monitor/), `15` test modules (`12` unit + `3` integration, `181` tests), `9` fixtures in [`fixtures/`](../fixtures/), static dark station board in [`site_dist/`](../site_dist/), Docker manifests, and GitHub Actions workflows.

---

## 1. Module Checklist (`docs/BLUEPRINT.md` vs repository)

### Source code (`src/plk_monitor/`, 18 files)
| Module | Status | Notes |
|---|---|---|
| `src/plk_monitor/__init__.py` | `DONE` | Package metadata (`__version__ = "0.1.0"`) |
| `src/plk_monitor/__main__.py` | `DONE` | Enables `python -m plk_monitor` |
| `src/plk_monitor/main.py` | `DONE` | `PollerService` (`_poll_lock`, incomplete-pagination cursor guard, `410` mid-pagination handling, empty `/schedules` caching, per-station rehydration, report catch-up, 30d retention), `create_asgi_app`, CLI |
| `src/plk_monitor/config.py` | `DONE` | Precedence CLI > Env/.env > YAML > defaults, `SecretStr`, port `443` webhook rule, fail-fast validation (exit `2`), separate `monitor_demo.db` / `monitor_live.db` defaults |
| `src/plk_monitor/logging_config.py` | `DONE` | JSON/console logging + `RedactingFilter` (expanded secret keys, exception redaction, CRLF log-injection protection) |
| `src/plk_monitor/models.py` | `DONE` | Typed domain models (`TrainOperationRecord`, `TrainSnapshot`, `ScheduleTrainMeta`, `DailyNetworkStats`, `AlertEvent` with `course_key`, `QuotaStatus`, `DailyStats`) |
| `src/plk_monitor/api_contract.py` | `DONE` | `TrainDataProvider`, `LivePlkApiClient` (`fullRoute=true` + `dictionaries=true` on `/schedules`, `origin_station`/`destination_station` extraction, `_safe_bool`), `MockPlkApiClient` (shifts timestamps to `operating_date` / `reference_now_local`) |
| `src/plk_monitor/http_client.py` | `DONE` | `httpx.AsyncClient`, TLS >= 1.2, retry/backoff, `429`/`410` handling |
| `src/plk_monitor/quota.py` | `DONE` | `DualWindowBudgeter` (`90/h`, `900/day`, `44/d` retry reserve) + SQLite `quota_ledger` |
| `src/plk_monitor/scheduler.py` | `DONE` | `AdaptiveScheduler` (peak `90s` / idle `300s`, churn switch, pacing guard) |
| `src/plk_monitor/cache.py` | `DONE` | `CacheProtocol`, `InMemoryTTLCache` (`60s`), `stale-if-error` |
| `src/plk_monitor/storage.py` | `DONE` | `SqliteStorage` (WAL, `RLock`, idempotent migrations for `delay_snapshots`, `sent_alerts.course_key`, and `schedule_metadata.origin_station`/`destination_station`, `prune_old_records(keep_days=30)`) + `StorageProtocol` |
| `src/plk_monitor/alerts.py` | `DONE` | `AlertEngine`, delay/cancellation thresholds, `60m` persistent **per-course** cooldown (`course_key`), SSRF-guarded webhook (port `443`) |
| `src/plk_monitor/ssrf.py` | `DONE` | SSRF guard + IP pinning + SNI + backslash rejection + optional port allowlist |
| `src/plk_monitor/web.py` | `DONE` | FastAPI `/status` and `/health` (cache/DB only, security headers `nosniff`/`DENY`/`no-referrer`/`no-store`, safe `500` handler) |
| `src/plk_monitor/daily_stats.py` | `DONE` | Unique-course aggregation (excludes `Scheduled` from punctuality, clamps negative delays, excludes `Cancelled` from `max_delay`), `10:00 Europe/Warsaw` schedule + `00:00–02:00` catch-up |
| `src/plk_monitor/site_export.py` | `DONE` | Read-only SQLite exporter (`mode=ro`, `PRAGMA query_only`, `NamedTemporaryFile`, `0` API calls) -> `site_dist/stats.json` (unique-course dedup, terminal-stop synthetic timestamp stripping, route endpoints, full `trains[]`, `7–14` day history) |
| `src/plk_monitor/site_publish.py` | `DONE` | Safe publisher for the 4 allowlisted files in `site_dist/` -> `gh-pages` (validates top-level `stats.json` keys, blocks `-`-prefixed URLs, redacts `git` errors, `--dry-run`) |

### Tests (`tests/`, 15 test modules + `conftest.py`, 181 tests)
| Module | Status | Notes |
|---|---|---|
| `tests/conftest.py` | `DONE` | Shared test fixtures |
| `tests/unit/test_rate_limiter.py` | `DONE` | `5` tests PASS |
| `tests/unit/test_scheduler.py` | `DONE` | `4` tests PASS |
| `tests/unit/test_http_retry.py` | `DONE` | `7` tests PASS |
| `tests/unit/test_cache_stale.py` | `DONE` | `3` tests PASS |
| `tests/unit/test_alert_dedup.py` | `DONE` | `6` tests PASS (incl. per-course cooldown isolation) |
| `tests/unit/test_security_redaction.py` | `DONE` | `3` tests PASS (incl. exception & CRLF redaction) |
| `tests/unit/test_config_validation.py` | `DONE` | `15` tests PASS (incl. default `10:00` schedule) |
| `tests/unit/test_ssrf_guard.py` | `DONE` | `66` tests PASS (incl. backslash and non-`443` port rejection) |
| `tests/unit/test_api_contract.py` | `DONE` | `8` tests PASS (incl. `_safe_bool`, `MockPlkApiClient` time shift, route endpoints) |
| `tests/unit/test_daily_report.py` | `DONE` | `6` tests PASS (dedup, `Scheduled` exclusion, `10:00` CET/CEST & `23:15`, catch-up `00:00–02:00`) |
| `tests/unit/test_site_export.py` | `DONE` | `24` tests PASS (dedup, terminal-stop stripping, `schedule_metadata` enrichment, `5m` threshold, read-only, `network_stats`, CLI `--demo`) |
| `tests/unit/test_site_publish.py` | `DONE` | `20` tests PASS (4-file allowlist, top-level JSON key validation, `-`-prefixed URL block) |
| `tests/integration/test_api_status_health.py` | `DONE` | `6` tests PASS (incl. HTTP security headers) |
| `tests/integration/test_poller_e2e.py` | `DONE` | `5` tests PASS (incl. incomplete pagination cursor guard & `prune_old_records`) |
| `tests/integration/test_demo_cli.py` | `DONE` | `3` tests PASS (`--demo --once --generate-daily-report`, exit `2`, ASGI lifespan) |

### Fixtures, configuration, CI, Docker, and static web layer
| Item | Status | Notes |
|---|---|---|
| `fixtures/*.json` (9 files) | `DONE` | `data_version_v1/v2`, `operations_normal/delayed/empty_delta/statistics`, `error_410/429/503` (station IDs `33506`, `80416`, `83501`) |
| `pyproject.toml`, `.env.example`, `.gitignore`, `LICENSE`, `AGENTS.md` | `DONE` | MIT license added; `.env`, `data/`, `output/` ignored; redundant `ruff.format.exclude` and stale Twitter Card comment removed |
| `config.yaml` | `DONE` | 6 stations verified via live `GET /api/v1/dictionaries/stations` (all carriers); legacy `train_number` field documented |
| `.gitleaks.toml` | `DONE` | Rules + allowlists (`.env.example`, `docs/BLUEPRINT.md`, `tests/`, `site_dist/stats.json` `route_key`) |
| `.github/workflows/ci.yml` | `DONE` | `lint-type-test` (`ruff`, `mypy`, `pytest`), `secret-scan` (`gitleaks`), `docker-build-check` (dead `if [ -f Dockerfile ]` removed) |
| `.github/workflows/live_monitor.yml` | `DONE` | Manual `workflow_dispatch` LIVE run (automatic `schedule` removed due to 3.5–7h free-tier cron delays), ephemeral git auth header, 30d pruning + `PRAGMA integrity_check`, publishes `gh-pages` when `force_publish=true` or due per `config.yaml` |
| `Dockerfile`, `.dockerignore`, `docker-compose.yml` | `DONE` | Multi-stage `python:3.12-slim`, non-root `UID 10001`, `read_only: true`, `cap_drop: ALL`, `127.0.0.1:8000`, `tmpfs /tmp`, default `DATABASE_URL` aligned to `monitor_live.db`, duplicate compose `healthcheck` removed |
| `site_dist/index.html`, `styles.css`, `app.js`, `stats.json` | `DONE` | Polish static dark station board (strict CSP + `no-referrer`, zero `innerHTML`/`eval`), static-snapshot badge (`DANE STATYCZNE`), clickable SVG map + `ZKA Krosno → Zagórz`, KPI cards, `network_stats`, dedicated `?station=&tab=` view (`Przyjazdy` left, `Odjazdy` right), same-day upcoming filter with `+5` pagination, 14-day trend chart. Committed `stats.json` is regenerated via `--demo`. |

---

## 2. Recent Verification Results

| Command / Gate | Status | Result |
|---|---|---|
| `ruff check .` (`G11`) | `PASS` | `All checks passed!` (exit `0`) |
| `ruff format --check .` (`G11`) | `PASS` | `38 files already formatted` (exit `0`) |
| `mypy src/` (`G11`) | `PASS` | `Success: no issues found in 18 source files` (exit `0`) |
| `pytest -v` (full suite) | `PASS` | `181 passed, 1 warning` (`StarletteDeprecationWarning` in `fastapi/testclient.py`) |
| `python -m plk_monitor.site_publish --dry-run` | `PASS` | `Dry-run OK (not pushed): app.js, index.html, stats.json, styles.css -> origin/gh-pages` |
| Browser check (`site_dist/`, desktop `1280x900` + mobile `375x812`) | `PASS` | `0` console/network errors (`4/4` HTTP `200`), `0` horizontal overflow, SVG map filtering, carrier badges, station boards, stale banner, zero `innerHTML`/`eval` |
| GitHub Actions CI (`.github/workflows/ci.yml`) | `PASS (CI)` | Green (`lint-type-test`, `secret-scan`, `docker-build-check`) |
| `G1` (`gitleaks`) | `PASS (CI)` | Green in CI (`gitleaks/gitleaks-action@v2`); `gitleaks` CLI not installed locally |
| `G2` (`git check-ignore`) | `PASS` | `.env`, `data/*.db`, `output/` ignored; `.env.example` keeps `PLK_API_KEY=` blank |
| `G3`–`G9` (AppSec, redaction, TLS >= 1.2, SSRF, retry, quota, `/status`, `/health`) | `PASS` | Verified in `pytest -v` |
| `G10` (`Dockerfile` & `docker-compose.yml`) | `PASS (CI build)` | `docker build` green in CI; local runtime test (`UID 10001`, `read_only`, `/health`) pending on a Docker-enabled host |
| Live PKP PLK API + Swagger v1 | `PASS` | `/swagger/v1/swagger.json`, `/data-version`, `/dictionaries/stations`, `/dictionaries/carriers`, `/operations`, `/operations/statistics` verified; manual `Live Monitor & Pages Publish` runs `#3`–`#7` passed (later scheduled runs `#21`–`#24` revealed 3.5–7h queue delays before `schedule` was removed) |

---

## 3. Open Items

- **GitHub Actions LIVE schedule (paused):** automatic `schedule` was removed from `live_monitor.yml` due to irregular free-tier queue delays (3.5–7h gaps observed in runs `#21`–`#24`). Use manual `workflow_dispatch` or run locally / in Docker for continuous polling.
- **Runtime `docker compose` verification (`G10`):** CI validates `docker build`; runtime verification of `docker compose --profile demo` / `--profile live` (`id -u == 10001`, `read_only: true`, WAL writes, `/health`) remains to be run on a host with Docker.
- **24h live soak test & release tag:** observe continuous operation under live traffic (`410`/`429`, scheduled `gh-pages` publish at `10:00 Europe/Warsaw`) and tag `v0.1.0-mvp`.
- **`StarletteDeprecationWarning` in `fastapi/testclient.py`:** cosmetic upstream warning — recheck on future `fastapi`/`starlette` upgrade.
- **Known static export limitations:** SQLite does not record run mode, so `demo_mode` in `stats.json` reflects flags at export time (mitigated by separate `monitor_demo.db` / `monitor_live.db` defaults). `trains[]` exports all unique courses for the day; the browser filters to remaining same-day trains paginated by `5`.
