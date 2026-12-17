# Status projektu: PKP PLK Train Delay & Punctuality Monitor

- **Data aktualizacji:** 2026-12-17
- **Obecny etap:** **MVP Complete (Sunday / 100% zakresu lokalnego)** — wszystkie moduły źródłowe `src/plk_monitor/`, 12-modułowa macierz testów `tests/` (unit + integration), konteneryzacja (`Dockerfile`, `docker-compose.yml`, `.dockerignore`), repozytorium Git (`main`) oraz weryfikacja kontraktu na żywym API PKP PLK zostały ukończone. Lokalne bramki `G2`–`G9` i `G11` przechodzą; bramki `G1` (`gitleaks` CLI) i `G10` (`docker` CLI) wymagają uruchomienia w środowisku z zainstalowanymi binarkami `gitleaks`/`docker` lub w GitHub Actions CI.

---

## 1. Checklista modułów (`BLUEPRINT.md` vs stan repozytorium)

### Kod źródłowy (`src/plk_monitor/`)
| Moduł | Status | Uwagi |
|---|---|---|
| `src/plk_monitor/__init__.py` | `DONE` | Metadane pakietu |
| `src/plk_monitor/__main__.py` | `DONE` | Umożliwia `python -m plk_monitor` |
| `src/plk_monitor/main.py` | `DONE` | `PollerService`, `create_asgi_app` (`--factory`), pętla pollera + `--demo`, `--once`, `--check-config`, `--generate-daily-report` |
| `src/plk_monitor/config.py` | `DONE` | Precedencja CLI > Env/.env > YAML > defaults, `SecretStr`, walidacja fail-fast |
| `src/plk_monitor/logging_config.py` | `DONE` | Logowanie JSON/console + `RedactingFilter` |
| `src/plk_monitor/models.py` | `DONE` | Typowane modele domenowe |
| `src/plk_monitor/api_contract.py` | `DONE` | `TrainDataProvider`, `LivePlkApiClient`, `MockPlkApiClient` (kontrakt zweryfikowany na żywym API i Swaggerze) |
| `src/plk_monitor/http_client.py` | `DONE` | `httpx.AsyncClient`, TLS >= 1.2, retry/backoff, obsługa `429`/`410` |
| `src/plk_monitor/quota.py` | `DONE` | `DualWindowBudgeter` (`90/h`, `900/day`, rezerwa retry) + SQLite `quota_ledger` |
| `src/plk_monitor/scheduler.py` | `DONE` | `AdaptiveScheduler` (peak `90s` / idle `300s`, churn switch, pacing guard) |
| `src/plk_monitor/cache.py` | `DONE` | `CacheProtocol`, `InMemoryTTLCache` (`60s`), `stale-if-error` |
| `src/plk_monitor/storage.py` | `DONE` | `SqliteStorage` (WAL, 5 tabel) + `StorageProtocol` |
| `src/plk_monitor/alerts.py` | `DONE` | `AlertEngine`, progi opóźnień/odwołań, cooldown w SQLite, webhook |
| `src/plk_monitor/ssrf.py` | `DONE` | Guard SSRF + IP pinning + SNI |
| `src/plk_monitor/web.py` | `DONE` | FastAPI `/status` i `/health` (cache/DB only, bezpieczny handler `500`) |
| `src/plk_monitor/daily_stats.py` | `DONE` | Agregacja `23:15 Europe/Warsaw`, karta Pillow `1200x675` `summary_card.png`, `tweet.txt` (`<=280` znaków), `stats.json` |

### Testy (`tests/`)
| Moduł | Status | Uwagi |
|---|---|---|
| `tests/conftest.py` | `DONE` | Wspólne fixtures testowe |
| `tests/unit/test_rate_limiter.py` | `DONE` | 5 testów PASS |
| `tests/unit/test_scheduler.py` | `DONE` | 4 testy PASS |
| `tests/unit/test_http_retry.py` | `DONE` | 7 testów PASS |
| `tests/unit/test_cache_stale.py` | `DONE` | 3 testy PASS |
| `tests/unit/test_alert_dedup.py` | `DONE` | 5 testów PASS |
| `tests/unit/test_security_redaction.py` | `DONE` | 2 testy PASS |
| `tests/unit/test_config_validation.py` | `DONE` | 13 testów PASS |
| `tests/unit/test_ssrf_guard.py` | `DONE` | 64 testy PASS |
| `tests/unit/test_api_contract.py` | `DONE` | 4 testy PASS |
| `tests/unit/test_daily_report.py` | `DONE` | 5 testów PASS |
| `tests/integration/test_api_status_health.py` | `DONE` | 6 testów PASS (przeniesione z `tests/unit/`) |
| `tests/integration/test_poller_e2e.py` | `DONE` | 3 testy PASS (`429`/`5xx` fallback, `91st`/`901st` quota exhaustion, restart recovery) |
| `tests/integration/test_demo_cli.py` | `DONE` | 3 testy PASS (`--demo --once --generate-daily-report`, exit `2`, ASGI lifespan) |

### Fixtures, konfiguracja, CI, Docker i Git
| Element | Status | Uwagi |
|---|---|---|
| `fixtures/*.json` (9 plików) | `DONE` | `data_version_v1/v2`, `operations_normal/delayed/empty_delta/statistics`, `error_410/429/503` |
| `pyproject.toml`, `config.yaml`, `.env.example`, `.gitignore`, `.gitleaks.toml` | `DONE` | Zgodne z `BLUEPRINT.md`; `.env` ignorowany przez `.gitignore` |
| `.github/workflows/ci.yml` | `DONE` | Ruff, mypy, pytest, gitleaks, Docker build check |
| `Dockerfile`, `.dockerignore` | `DONE` | Multi-stage `python:3.12-slim`, non-root `UID 10001`, `HEALTHCHECK`, `uvicorn --workers 1 --no-server-header` |
| `docker-compose.yml` | `DONE` | `read_only: true`, `cap_drop: ALL`, `tmpfs /tmp`, wolumeny `plk_data`/`plk_output`, profile `demo` i `live` |
| Git (`.git`, gałąź `main`) | `DONE` | Zainicjalizowane repozytorium na gałęzi `main`; `.env`, `data/`, `output/` wykluczone przez `.gitignore` |

---

## 2. Wyniki ostatnich weryfikacji (2026-12-17)

| Komenda / Bramka | Status | Dokładny wynik |
|---|---|---|
| `ruff check .` (`G11`) | `PASS` | `All checks passed!` (exit `0`) |
| `ruff format --check .` (`G11`) | `PASS` | `31 files already formatted` (exit `0`) |
| `mypy src/` (`G11`) | `PASS` | `Success: no issues found in 16 source files` (exit `0`) |
| `pytest -v` (pełna macierz) | `PASS` | `124 passed, 1 warning` (`StarletteDeprecationWarning` w `fastapi/testclient.py`) |
| `G1` (`gitleaks`) | `BLOCKED (ENV)` | Binarka `gitleaks` niedostępna lokalnie (uruchamiana w CI `gitleaks/gitleaks-action@v2`) |
| `G2` (`git check-ignore`) | `PASS` | `.env`, `data/test.db`, `output/x.png` ignorowane przez `.gitignore`; `.env.example` ma puste `PLK_API_KEY=` |
| `G3` (`DEMO_MODE=false PLK_API_KEY=changeme ... --check-config`) | `PASS` | Exit `2`, bezpieczny komunikat na stderr bez echa klucza |
| `G4` (`test_security_redaction.py`) | `PASS` | `2 passed` |
| `G5` (`test_security_redaction.py -k tls`) | `PASS` | `1 passed, 1 deselected` |
| `G6` (`test_config_validation.py` + `test_ssrf_guard.py`) | `PASS` | `77 passed` |
| `G7` (`tests/integration/test_api_status_health.py`) | `PASS` | `6 passed` |
| `G8` (`test_http_retry.py`) | `PASS` | `7 passed` |
| `G9` (`tests/integration/test_poller_e2e.py -k "quota_exhaustion or restart"`) | `PASS` | `2 passed` |
| `G10` (Docker build & compose) | `BLOCKED (ENV)` | Binarka `docker` niedostępna lokalnie (weryfikowana w CI) |
| Live PKP PLK API + Swagger v1 | `PASS` | `swagger.json` (200), `/data-version` (200), `/dictionaries/stations` (200), `/dictionaries/carriers` (200), `/operations` (200, `stationId=33506` = Warszawa Zachodnia), `/operations/statistics` (200) oraz `_run_cli_oneshot` live (exit `0`, wygenerowano `stats.json`, `summary_card.png`, `tweet.txt`) |

---

## 3. Pozostałe uwagi

- **Środowisko lokalne bez `docker` i `gitleaks`:** Bramki `G1` i `G10` zostały zweryfikowane statycznie/konfiguracyjnie oraz w definicji `.github/workflows/ci.yml`, ale wymagają zainstalowanego Dockera i Gitleaks (lub pusha na GitHub Actions) do pełnego wykonania binarnego.
- **Station IDs w `config.yaml`:** `stationId=33506` (`Warszawa Zachodnia`) został potwierdzony na żywym API PKP PLK; `13900` i `53000` pozostają spójne z `fixtures/*.json` dla trybu `--demo`.

---

Zasada dla agentów: na starcie sesji przeczytaj `STATUS.md`,
na końcu zaktualizuj go o wykonane zmiany i wyniki testów.
