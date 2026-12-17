# Status projektu: PKP PLK Train Delay & Punctuality Monitor

- **Data aktualizacji:** 2026-12-17
- **Obecny etap:** **MVP Core Complete & Live API Verified** — wdrożono wszystkie `16` modułów źródłowych `src/plk_monitor/`, `13`-modułową macierz testów `tests/` (`10` unit + `3` integration, `124` testy), `9` fixtures w `fixtures/`, konteneryzację (`Dockerfile`, `docker-compose.yml`, `.dockerignore`), repozytorium Git (`main`) oraz weryfikację kontraktu na żywym API PKP PLK i `/swagger/v1/swagger.json`. Lokalne bramki jakości (`ruff check .`, `ruff format --check .`, `mypy src/`, `pytest -v`, `G2`–`G9`) przechodzą; GitHub Actions CI (`.github/workflows/ci.yml`: `lint-type-test`, `secret-scan`, `docker-build-check`) jest zielone po poprawkach `.gitleaks.toml` i `.github/workflows/ci.yml`.

---

## 1. Checklista modułów (`BLUEPRINT.md` vs stan repozytorium)

### Kod źródłowy (`src/plk_monitor/`, 16 plików)
| Moduł | Status | Uwagi |
|---|---|---|
| `src/plk_monitor/__init__.py` | `DONE` | Metadane pakietu (`__version__ = "0.1.0"`) |
| `src/plk_monitor/__main__.py` | `DONE` | Umożliwia `python -m plk_monitor` |
| `src/plk_monitor/main.py` | `DONE` | `PollerService`, `create_asgi_app` (`--factory`), pętla pollera + `--demo`, `--once`, `--check-config`, `--generate-daily-report` |
| `src/plk_monitor/config.py` | `DONE` | Precedencja CLI > Env/.env > YAML > defaults, `SecretStr`, walidacja fail-fast (exit `2`) |
| `src/plk_monitor/logging_config.py` | `DONE` | Logowanie JSON/console + `RedactingFilter` |
| `src/plk_monitor/models.py` | `DONE` | Typowane modele domenowe (`TrainOperationRecord`, `TrainSnapshot`, `AlertEvent`, `QuotaStatus`, `DailyStats`) |
| `src/plk_monitor/api_contract.py` | `DONE` | `TrainDataProvider`, `LivePlkApiClient`, `MockPlkApiClient` (kontrakt zweryfikowany na żywym API i Swaggerze v1) |
| `src/plk_monitor/http_client.py` | `DONE` | `httpx.AsyncClient`, TLS >= 1.2, retry/backoff, obsługa `429`/`410` |
| `src/plk_monitor/quota.py` | `DONE` | `DualWindowBudgeter` (`90/h`, `900/day`, rezerwa retry) + SQLite `quota_ledger` |
| `src/plk_monitor/scheduler.py` | `DONE` | `AdaptiveScheduler` (peak `90s` / idle `300s`, churn switch, pacing guard) |
| `src/plk_monitor/cache.py` | `DONE` | `CacheProtocol`, `InMemoryTTLCache` (`60s`), `stale-if-error` |
| `src/plk_monitor/storage.py` | `DONE` | `SqliteStorage` (WAL, 5 tabel) + `StorageProtocol` |
| `src/plk_monitor/alerts.py` | `DONE` | `AlertEngine`, progi opóźnień/odwołań, cooldown w SQLite, webhook |
| `src/plk_monitor/ssrf.py` | `DONE` | Guard SSRF + IP pinning + SNI |
| `src/plk_monitor/web.py` | `DONE` | FastAPI `/status` i `/health` (cache/DB only, bezpieczny handler `500`) |
| `src/plk_monitor/daily_stats.py` | `DONE` | Agregacja `23:15 Europe/Warsaw`, karta Pillow `1200x675` `summary_card.png`, `tweet.txt` (`<=280` znaków), `stats.json` |

### Testy (`tests/`, 13 modułów testowych + `conftest.py`, 124 testy)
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
| `tests/integration/test_api_status_health.py` | `DONE` | 6 testów PASS |
| `tests/integration/test_poller_e2e.py` | `DONE` | 3 testy PASS (`429`/`5xx` fallback, `91st`/`901st` quota exhaustion, restart recovery) |
| `tests/integration/test_demo_cli.py` | `DONE` | 3 testy PASS (`--demo --once --generate-daily-report`, exit `2`, ASGI lifespan) |

### Fixtures, konfiguracja, CI, Docker i Git
| Element | Status | Uwagi |
|---|---|---|
| `fixtures/*.json` (9 plików) | `DONE` | `data_version_v1/v2`, `operations_normal/delayed/empty_delta/statistics`, `error_410/429/503` |
| `pyproject.toml`, `.env.example`, `.gitignore` | `DONE` | Zgodne z `BLUEPRINT.md`; `.env` ignorowany przez `.gitignore` |
| `config.yaml` | `DONE` | `33506` = `Warszawa Zachodnia` z `/api/v1/dictionaries/stations`; `13900`/`53000` (demo) oraz `schedule_id`/`order_id` oznaczone jako Abstract/Placeholder |
| `.gitleaks.toml` | `DONE` | Poprawione reguły i allowlisty (`^\.env\.example$`, `^BLUEPRINT\.md$`, `^tests/`) — CI `secret-scan` zielone |
| `.github/workflows/ci.yml` | `DONE` | Poprawiony workflow (`lint-type-test`, `secret-scan`, `docker-build-check`) — zielony w GitHub Actions CI |
| `Dockerfile`, `.dockerignore` | `DONE` | Multi-stage `python:3.12-slim`, non-root `UID 10001`, `HEALTHCHECK`, `uvicorn --workers 1 --no-server-header` |
| `docker-compose.yml` | `DONE` | `read_only: true`, `cap_drop: ALL`, `tmpfs /tmp`, wolumeny `plk_data`/`plk_output`, profile `demo` i `live` |
| Git (`.git`, gałąź `main`) | `DONE` | Repo na gałęzi `main` (`origin` GitHub); `.env`, `data/`, `output/` wykluczone przez `.gitignore` |

---

## 2. Wyniki ostatnich weryfikacji (2026-12-17)

| Komenda / Bramka | Status | Dokładny wynik |
|---|---|---|
| `ruff check .` (`G11`) | `PASS` | `All checks passed!` (exit `0`, uruchomione po aktualizacjach `config.yaml`, `README.md`, `BLUEPRINT.md`, `STATUS.md`) |
| `ruff format --check .` (`G11`) | `PASS` | `31 files already formatted` (exit `0`) |
| `mypy src/` (`G11`) | `PASS` | `Success: no issues found in 16 source files` (exit `0`) |
| `pytest -v` (pełna macierz) | `PASS` | `124 passed, 1 warning in 8.08s` (exit `0`, po aktualizacji `config.yaml`; `StarletteDeprecationWarning` w `fastapi/testclient.py`) |
| GitHub Actions CI (`.github/workflows/ci.yml`) | `PASS (CI)` | Zielone po poprawkach `.gitleaks.toml` i `.github/workflows/ci.yml` (`lint-type-test`, `secret-scan`, `docker-build-check`) |
| `G1` (`gitleaks`) | `PASS (CI) / BRAK BINARKI LOKALNIE` | Zielone w CI (`gitleaks/gitleaks-action@v2` po poprawkach `.gitleaks.toml`); lokalnie brak CLI `gitleaks` |
| `G2` (`git check-ignore`) | `PASS` | `.env`, `data/test.db`, `output/x.png` ignorowane przez `.gitignore`; `.env.example` ma puste `PLK_API_KEY=` |
| `G3` (`DEMO_MODE=false PLK_API_KEY=changeme ... --check-config`) | `PASS` | Zweryfikowane przez `test_check_config_fails_fast_with_exit_2_on_placeholder_key` w `pytest` (exit `2`, brak echa klucza) |
| `G4` (`test_security_redaction.py`) | `PASS` | `2 passed` (w ramach `pytest -v`) |
| `G5` (`test_security_redaction.py -k tls`) | `PASS` | `1 passed` (w ramach `pytest -v`; TLS `>= 1.2`, brak `verify=False`) |
| `G6` (`test_config_validation.py` + `test_ssrf_guard.py`) | `PASS` | `77 passed` (`13 + 64` w ramach `pytest -v`) |
| `G7` (`tests/integration/test_api_status_health.py`) | `PASS` | `6 passed` (w ramach `pytest -v`) |
| `G8` (`test_http_retry.py`) | `PASS` | `7 passed` (w ramach `pytest -v`) |
| `G9` (`tests/integration/test_poller_e2e.py`) | `PASS` | `3 passed` (`429`/`5xx`, quota exhaustion `91st`/`901st`, restart recovery w ramach `pytest -v`) |
| `G10` (`Dockerfile` & `docker-compose.yml`) | `PASS (CI build) / DO DOMKNIĘCIA LOKALNIE` | `docker build` przechodzi w CI (`docker-build-check`); lokalnie brak CLI `docker` do weryfikacji runtime `docker compose --profile demo` (`UID 10001`, `read_only`, `/health`) |
| Live PKP PLK API + Swagger v1 | `PASS` | `swagger.json` (200), `/data-version` (200), `/dictionaries/stations` (200, `stationId=33506` = `Warszawa Zachodnia`), `/dictionaries/carriers` (200), `/operations` (200), `/operations/statistics` (200) oraz live oneshot CLI (`stats.json`, `summary_card.png`, `tweet.txt`) |

---

## 3. Co pozostaje do domknięcia

- **Docelowa konfiguracja tras produkcyjnych w `config.yaml`:** `station_id="33506"` (`Warszawa Zachodnia`) jest potwierdzone przez `/api/v1/dictionaries/stations`, natomiast `13900` (`Gdansk Glowny (Demo)`) i `53000` (`Poznan Glowny (Demo)`) są nadal testowymi ID spójnymi z `fixtures/*.json` dla `--demo`, a `schedule_id` (`SYNTH_2026_*`) oraz `order_id` (`"1"`) mają status Abstract/Placeholder — przed uruchomieniem produkcyjnym należy zastąpić je docelowymi identyfikatorami z żywego API.
- **Lokalna / docelowa weryfikacja runtime `docker compose` (`G10`):** CI weryfikuje sam build obrazu (`docker build -t plk-monitor:ci .`), natomiast pełny test uruchomienia `docker compose --profile demo` / `--profile live` (`id -u == 10001`, `read_only: true`, zapis SQLite WAL i kart PNG na wolumenach, `/health`) pozostaje do wykonania na hoście z uruchomionym Dockerem.
- **Soak test 24h na żywym API i tag wydania:** obserwacja pracy ciągłej pod realnym ruchem (w tym ewentualnych rzeczywistych odpowiedzi `HTTP 410 Gone` / `429 Retry-After` oraz automatycznego generowania raportu o `23:15 Europe/Warsaw`) oraz utworzenie tagu wydania (np. `v0.1.0-mvp`).
- **Zależność `fastapi/testclient.py` (`StarletteDeprecationWarning`):** kosmetyczne ostrzeżenie z zewnętrznego pakietu przy użyciu `httpx` w testach — do weryfikacji przy przyszłej aktualizacji `fastapi`/`starlette`.

---

Zasada dla agentów: na starcie sesji przeczytaj `STATUS.md`,
na końcu zaktualizuj go o wykonane zmiany i wyniki testów.
