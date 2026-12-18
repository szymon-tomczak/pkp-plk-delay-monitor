# Status projektu: PKP PLK Train Delay & Punctuality Monitor

- **Data aktualizacji:** 2026-12-18
- **Obecny etap:** **MVP Complete, Live API Verified & Static Board Ready** — wdrożono `18` modułów źródłowych `src/plk_monitor/`, `15`-modułową macierz testów `tests/` (`12` unit + `3` integration, `161` testów), `9` fixtures w `fixtures/`, statyczną tablicę dworcową `site_dist/` (ciemny motyw + mapa SVG + katalog 28 składów PKP IC ze stacji Tarnów), konteneryzację (`Dockerfile`, `docker-compose.yml`, `.dockerignore`), weryfikację 6 stacji w żywym API PKP PLK (Małopolska, Podkarpacie / Kraków–Krosno i Warszawa Zachodnia — wszyscy przewoźnicy), klucz unikalności `delay_snapshots` z `(schedule_id, order_id)`, wzbogacanie metadanych z `/api/v1/schedules`, statystykę krajową `network_stats` z `/api/v1/operations/statistics` oraz workflow `.github/workflows/ci.yml` i `.github/workflows/live_monitor.yml`. Usunięto przestarzałe generowanie plików Twitterowych (`summary_card.png`, `tweet.txt`, zależność `Pillow`); raport dzienny zapisuje wyłącznie `stats.json`.

---

## 1. Checklista modułów (`BLUEPRINT.md` vs stan repozytorium)

### Kod źródłowy (`src/plk_monitor/`, 18 plików)
| Moduł | Status | Uwagi |
|---|---|---|
| `src/plk_monitor/__init__.py` | `DONE` | Metadane pakietu (`__version__ = "0.1.0"`) |
| `src/plk_monitor/__main__.py` | `DONE` | Umożliwia `python -m plk_monitor` |
| `src/plk_monitor/main.py` | `DONE` | `PollerService`, `create_asgi_app` (`--factory`), pętla pollera + `--demo`, `--once`, `--check-config`, `--generate-daily-report` |
| `src/plk_monitor/config.py` | `DONE` | Precedencja CLI > Env/.env > YAML > defaults, `SecretStr`, walidacja fail-fast (exit `2`), rozdzielone domyślne bazy `monitor_demo.db` / `monitor_live.db` |
| `src/plk_monitor/logging_config.py` | `DONE` | Logowanie JSON/console + `RedactingFilter` |
| `src/plk_monitor/models.py` | `DONE` | Typowane modele domenowe (`TrainOperationRecord`, `TrainSnapshot`, `ScheduleTrainMeta`, `DailyNetworkStats`, `AlertEvent`, `QuotaStatus`, `DailyStats`) |
| `src/plk_monitor/api_contract.py` | `DONE` | `TrainDataProvider`, `LivePlkApiClient`, `MockPlkApiClient` (`/data-version`, `/operations`, `/schedules`, `/operations/statistics`) |
| `src/plk_monitor/http_client.py` | `DONE` | `httpx.AsyncClient`, TLS >= 1.2, retry/backoff, obsługa `429`/`410` |
| `src/plk_monitor/quota.py` | `DONE` | `DualWindowBudgeter` (`90/h`, `900/day`, rezerwa retry `44/d`) + SQLite `quota_ledger` |
| `src/plk_monitor/scheduler.py` | `DONE` | `AdaptiveScheduler` (peak `90s` / idle `300s`, churn switch, pacing guard) |
| `src/plk_monitor/cache.py` | `DONE` | `CacheProtocol`, `InMemoryTTLCache` (`60s`), `stale-if-error` |
| `src/plk_monitor/storage.py` | `DONE` | `SqliteStorage` (WAL, 7 tabel: `tracked_routes`, `delay_snapshots` z kluczem kursu `(schedule_id, order_id)`, `schedule_metadata`, `daily_network_stats`, `sent_alerts`, `quota_ledger`, `poller_state`) + `StorageProtocol` |
| `src/plk_monitor/alerts.py` | `DONE` | `AlertEngine`, progi opóźnień/odwołań, cooldown `60m` w SQLite, webhook |
| `src/plk_monitor/ssrf.py` | `DONE` | Guard SSRF + IP pinning + SNI |
| `src/plk_monitor/web.py` | `DONE` | FastAPI `/status` i `/health` (cache/DB only, bezpieczny handler `500`) |
| `src/plk_monitor/daily_stats.py` | `DONE` | Agregacja `23:15 Europe/Warsaw` i zapis `stats.json` (usunięto `summary_card.png`, `tweet.txt` oraz zależność `Pillow`) |
| `src/plk_monitor/site_export.py` | `DONE` | Eksporter SQLite (`mode=ro`, `PRAGMA query_only`, `0` wywołań API) → `site_dist/stats.json` (unikalny kurs na dobę, próg `5` min, `network_stats`, do `250` kursów w `trains[]`, historia `7–14` dni) |
| `src/plk_monitor/site_publish.py` | `DONE` | Bezpieczna publikacja dokładnie 4 plików z `site_dist/` na gałąź `gh-pages` (twarde blokady niepożądanych plików oraz `main`/`master`, `--dry-run`) |

### Testy (`tests/`, 15 modułów testowych + `conftest.py`, 161 testów)
| Moduł | Status | Uwagi |
|---|---|---|
| `tests/conftest.py` | `DONE` | Wspólne fixtures testowe |
| `tests/unit/test_rate_limiter.py` | `DONE` | `5` testów PASS |
| `tests/unit/test_scheduler.py` | `DONE` | `4` testy PASS |
| `tests/unit/test_http_retry.py` | `DONE` | `7` testów PASS |
| `tests/unit/test_cache_stale.py` | `DONE` | `3` testy PASS |
| `tests/unit/test_alert_dedup.py` | `DONE` | `5` testów PASS |
| `tests/unit/test_security_redaction.py` | `DONE` | `2` testy PASS |
| `tests/unit/test_config_validation.py` | `DONE` | `14` testów PASS |
| `tests/unit/test_ssrf_guard.py` | `DONE` | `64` testy PASS |
| `tests/unit/test_api_contract.py` | `DONE` | `5` testów PASS |
| `tests/unit/test_daily_report.py` | `DONE` | `4` testy PASS (matematyka punktualności, harmonogram `23:15`, zapis wyłącznie `stats.json`) |
| `tests/unit/test_site_export.py` | `DONE` | `17` testów PASS (deduplikacja kursów, próg `5` min, brak sieci, `mode=ro`, `network_stats`, CLI `--demo`) |
| `tests/unit/test_site_publish.py` | `DONE` | `18` testów PASS (biała lista 4 plików, blokady `.env`/`*.db`/`main`/`master`, `--dry-run`) |
| `tests/integration/test_api_status_health.py` | `DONE` | `6` testów PASS |
| `tests/integration/test_poller_e2e.py` | `DONE` | `4` testy PASS (`429`/`5xx` fallback, `91st`/`901st` quota exhaustion, restart recovery, multi-train storage) |
| `tests/integration/test_demo_cli.py` | `DONE` | `3` testy PASS (`--demo --once --generate-daily-report` tworzący wyłącznie `stats.json`, exit `2`, ASGI lifespan) |

### Fixtures, konfiguracja, CI, Docker i Warstwa WWW
| Element | Status | Uwagi |
|---|---|---|
| `fixtures/*.json` (9 plików) | `DONE` | `data_version_v1/v2`, `operations_normal/delayed/empty_delta/statistics`, `error_410/429/503` (oparte o stacje `33506`, `80416`, `83501`) |
| `pyproject.toml`, `.env.example`, `.gitignore` | `DONE` | Zależności bez `Pillow`; `.env`, `data/`, `output/` wykluczone przez `.gitignore` |
| `config.yaml` | `DONE` | 6 stacji zweryfikowanych w żywym `GET /api/v1/dictionaries/stations` (wszyscy przewoźnicy): `80416` (`Kraków Główny`), `80630` (`Tarnów`), `83410` (`Jasło`), `83501` (`Krosno`), `82669` (`Rzeszów Główny`), `33506` (`Warszawa Zachodnia`) |
| `.gitleaks.toml` | `DONE` | Reguły + allowlisty (`.env.example`, `BLUEPRINT.md`, `tests/`, `site_dist/stats.json` `route_key`) |
| `.github/workflows/ci.yml` | `DONE` | `lint-type-test` (`ruff`, `mypy`, `pytest`), `secret-scan` (`gitleaks`), `docker-build-check` |
| `.github/workflows/live_monitor.yml` | `DONE` | Automatyzacja LIVE: `cron: "*/30 * * * *"` + `workflow_dispatch` (`force_publish`), `secrets.PLK_API_KEY`, baza `data/monitor_live.db` w `actions/cache` (z `PRAGMA wal_checkpoint(TRUNCATE)`), po `23:15 Europe/Warsaw` eksport `site_export` + publikacja na `gh-pages` przez `site_publish.py` |
| `Dockerfile`, `.dockerignore`, `docker-compose.yml` | `DONE` | Multi-stage `python:3.12-slim`, non-root `UID 10001`, `read_only: true`, `cap_drop: ALL`, `tmpfs /tmp`, wolumeny `plk_data`/`plk_output`, profile `demo` i `live` |
| `site_dist/index.html`, `styles.css`, `app.js`, `stats.json` | `DONE` | Statyczna ciemna tablica dworcowa (ścisłe CSP, zero `innerHTML`/`eval`): mapa SVG 6 stacji + `ZKA Krosno → Zagórz`, kafelki KPI, sekcja `network_stats`, filtry (stacja, przewoźnik, wyszukiwarka, opóźnione/odwołane), wykres trendu, pasek nieaktualnych danych `>30h` oraz modal szczegółów z katalogiem **28 pociągów PKP Intercity ze stacji Tarnów** (SVG taboru + jawny stan braku zestawienia dla nieznanych pociągów) |

---

## 2. Wyniki ostatnich weryfikacji (2026-12-18)

| Komenda / Bramka | Status | Dokładny wynik |
|---|---|---|
| `ruff check .` (`G11`) | `PASS` | `All checks passed!` (exit `0`) |
| `ruff format --check .` (`G11`) | `PASS` | `35 files already formatted` (exit `0`) |
| `mypy src/` (`G11`) | `PASS` | `Success: no issues found in 18 source files` (exit `0`) |
| `pytest -v` (pełna macierz) | `PASS` | `161 passed, 1 warning` (`StarletteDeprecationWarning` w `fastapi/testclient.py`) |
| `python -m plk_monitor.site_publish --dry-run` | `PASS` | `Dry-run OK (not pushed): app.js, index.html, stats.json, styles.css -> origin/gh-pages` |
| Weryfikacja w przeglądarce (`site_dist/`, desktop `1280x900` + mobile `375x812`) | `PASS` | `0` błędów konsoli i sieci (`4/4` HTTP `200`), `0` poziomego przepełnienia; działające filtrowanie mapką SVG, filtr problemów, odznaki przewoźników, katalog `28` składów Tarnów z SVG (`IC Wetlina`, `IC Bieszczady`, `IC Malinowski`, `EIP Pendolino`), jawny brak składu dla nieznanych pociągów, baner `>30h`, `0` użyć `innerHTML`/`eval` |
| GitHub Actions CI (`.github/workflows/ci.yml`) | `PASS (CI)` | Zielone (`lint-type-test`, `secret-scan`, `docker-build-check`) |
| `G1` (`gitleaks`) | `PASS (CI) / BRAK BINARKI LOKALNIE` | Zielone w CI (`gitleaks/gitleaks-action@v2`); lokalnie brak CLI `gitleaks` |
| `G2` (`git check-ignore`) | `PASS` | `.env`, `data/*.db`, `output/` ignorowane przez `.gitignore`; `.env.example` ma puste `PLK_API_KEY=` |
| `G3`–`G9` (bezpieczeństwo, redakcja logów, TLS >= 1.2, SSRF, retry, kwota, `/status`, `/health`) | `PASS` | Zweryfikowane w ramach `pytest -v` (`test_security_redaction.py`, `test_config_validation.py`, `test_ssrf_guard.py`, `test_http_retry.py`, `test_api_status_health.py`, `test_poller_e2e.py`, `test_demo_cli.py`) |
| `G10` (`Dockerfile` & `docker-compose.yml`) | `PASS (CI build) / DO DOMKNIĘCIA LOKALNIE` | `docker build` przechodzi w CI (`docker-build-check`); lokalnie brak CLI `docker` do weryfikacji runtime `docker compose --profile demo` (`UID 10001`, `read_only`, `/health`) |
| Live PKP PLK API + Swagger v1 | `PASS` | Zweryfikowane `/swagger/v1/swagger.json`, `/data-version`, `/dictionaries/stations`, `/dictionaries/carriers`, `/operations`, `/operations/statistics` oraz ręczne przebiegi `Live Monitor & Pages Publish` (`#3`–`#7` `PASS`) |

---

## 3. Co pozostaje do domknięcia

- **Weryfikacja automatycznego harmonogramu `schedule` w GitHub Actions:** sekret `PLK_API_KEY` jest już skonfigurowany i ręczne uruchomienia `workflow_dispatch` (`#3`–`#7`) zakończyły się sukcesem; pozostaje potwierdzić pierwsze automatyczne uruchomienie `Scheduled` (oraz upewnić się, że `main` jest ustawiony jako `Default branch`; opcjonalnie przesunąć cron z `*/30 * * * *` na minuty poza szczytem kolejki, np. `11,41 * * * *`).
- **Lokalna / docelowa weryfikacja runtime `docker compose` (`G10`):** CI weryfikuje sam build obrazu (`docker build -t plk-monitor:ci .`), natomiast pełny test uruchomienia `docker compose --profile demo` / `--profile live` (`id -u == 10001`, `read_only: true`, zapis SQLite WAL i `stats.json` na wolumenach, `/health`) pozostaje do wykonania na hoście z uruchomionym Dockerem.
- **Soak test 24h na żywym API i tag wydania:** obserwacja pracy ciągłej pod realnym ruchem (w tym ewentualnych odpowiedzi `HTTP 410 Gone` / `429 Retry-After` oraz automatycznej publikacji `gh-pages` po `23:15 Europe/Warsaw`) i utworzenie tagu wydania (np. `v0.1.0-mvp`).
- **Zależność `fastapi/testclient.py` (`StarletteDeprecationWarning`):** kosmetyczne ostrzeżenie z zewnętrznego pakietu przy użyciu `httpx` w testach — do weryfikacji przy przyszłej aktualizacji `fastapi`/`starlette`.
- **Znane ograniczenia eksportu WWW:** (1) baza nie zapisuje trybu — `demo_mode` w `stats.json` pochodzi z ustawień/flagi `--demo` w momencie eksportu, dlatego rozdzielono domyślne pliki `data/monitor_demo.db` i `data/monitor_live.db`; (2) lista `trains[]` w `stats.json` jest przycinana do `250` najważniejszych kursów (najpierw odwołane i najbardziej opóźnione), natomiast `summary`, `routes[]` i `history` zawsze agregują 100% wszystkich unikalnych kursów zapisanych w SQLite.

---

Zasada dla agentów: na starcie sesji przeczytaj `STATUS.md`,
na końcu zaktualizuj go o wykonane zmiany i wyniki testów.
