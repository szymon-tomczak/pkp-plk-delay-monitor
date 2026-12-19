# Status projektu: PKP PLK Train Delay & Punctuality Monitor

- **Data aktualizacji:** 2026-12-19
- **Obecny etap:** **MVP Complete, Audited & Hardened** — wdrożono `18` modułów źródłowych `src/plk_monitor/`, `15`-modułową macierz testów `tests/` (`12` unit + `3` integration, `181` testów), `9` fixtures w `fixtures/`, statyczną ciemną tablicę dworcową `site_dist/` z dedykowanym widokiem stacji (`?station=...&tab=departures|arrivals`), relacjami pociągów (`origin_station` → `destination_station` z `/api/v1/schedules` `fullRoute=true`), klikalną mapą SVG, dynamicznymi etykietami okna tablicy stacyjnej, ładowaniem progresywnym po `5` pozycji oraz poprawkami po audycie live i bezpieczeństwa.

---

## 1. Checklista modułów (`BLUEPRINT.md` vs stan repozytorium)

### Kod źródłowy (`src/plk_monitor/`, 18 plików)
| Moduł | Status | Uwagi |
|---|---|---|
| `src/plk_monitor/__init__.py` | `DONE` | Metadane pakietu (`__version__ = "0.1.0"`) |
| `src/plk_monitor/__main__.py` | `DONE` | Umożliwia `python -m plk_monitor` |
| `src/plk_monitor/main.py` | `DONE` | `PollerService` (`_poll_lock`, ochrona przed awansem kursora przy niepełnej paginacji i `410` w środku paginacji, cache pustego `/schedules`, rehydracja per stacja, catch-up raportu i retencja 30d), `create_asgi_app`, CLI |
| `src/plk_monitor/config.py` | `DONE` | Precedencja CLI > Env/.env (case-insensitive `CONFIG_FILE` z obsługą `export`), `SecretStr`, port `443` dla webhooka, walidacja fail-fast (exit `2`), rozdzielone bazy `monitor_demo.db` / `monitor_live.db` |
| `src/plk_monitor/logging_config.py` | `DONE` | Logowanie JSON/console + `RedactingFilter` (rozszerzone klucze sekretów, redakcja wyjątków i ochrona przed CRLF log injection w `_ConsoleFormatter`) |
| `src/plk_monitor/models.py` | `DONE` | Typowane modele domenowe (`TrainOperationRecord`, `TrainSnapshot`, `ScheduleTrainMeta`, `DailyNetworkStats`, `AlertEvent` z `course_key`, `QuotaStatus`, `DailyStats`) |
| `src/plk_monitor/api_contract.py` | `DONE` | `TrainDataProvider`, `LivePlkApiClient` (`fullRoute=true` + `dictionaries=true` dla `/schedules`, ekstrakcja `origin_station`/`destination_station`, bezpieczne `_safe_bool`), `MockPlkApiClient` (przesuwanie znaczników czasu do `operating_date` / `reference_now_local`) |
| `src/plk_monitor/http_client.py` | `DONE` | `httpx.AsyncClient`, TLS >= 1.2, retry/backoff, obsługa `429`/`410` |
| `src/plk_monitor/quota.py` | `DONE` | `DualWindowBudgeter` (`90/h`, `900/day`, rezerwa retry `44/d`) + SQLite `quota_ledger` |
| `src/plk_monitor/scheduler.py` | `DONE` | `AdaptiveScheduler` (peak `90s` / idle `300s`, churn switch, pacing guard) |
| `src/plk_monitor/cache.py` | `DONE` | `CacheProtocol`, `InMemoryTTLCache` (`60s`), `stale-if-error` |
| `src/plk_monitor/storage.py` | `DONE` | `SqliteStorage` (WAL, `RLock`, migracje `delay_snapshots`, `sent_alerts.course_key` i `schedule_metadata.origin_station`/`destination_station`, aktualizacja `planned_*`, dezaktywacja przy pustej liście tras, `prune_old_records(keep_days=30)`) + `StorageProtocol` |
| `src/plk_monitor/alerts.py` | `DONE` | `AlertEngine`, progi opóźnień/odwołań, cooldown `60m` w SQLite **per kurs** (`course_key`), webhook SSRF-guarded (port `443`) |
| `src/plk_monitor/ssrf.py` | `DONE` | Guard SSRF + IP pinning + SNI + blokada `\` i opcjonalna allowlista portów |
| `src/plk_monitor/web.py` | `DONE` | FastAPI `/status` i `/health` (cache/DB only, spójne pola `train_name`/`carrier_code`, nagłówki bezpieczeństwa HTTP `nosniff`/`DENY`/`no-referrer`/`no-store`, bezpieczny handler `500`) |
| `src/plk_monitor/daily_stats.py` | `DONE` | Agregacja unikalnych kursów (spójna z `site_export`: bez `Scheduled` w punktualności, obcięcie ujemnych opóźnień, bez `Cancelled` w `max_delay`), harmonogram z `config.yaml` (`10:00 Europe/Warsaw`) + catch-up `00:00–02:00` |
| `src/plk_monitor/site_export.py` | `DONE` | Eksporter SQLite (`mode=ro`, `PRAGMA query_only`, allowlista tabel, `NamedTemporaryFile`, `0` API calls) → `site_dist/stats.json` (unikalny kurs na dobę + deduplikacja rewizji kursu, usuwanie syntetycznych czasów `planned_*`/`actual_*` na stacjach początkowych i końcowych, recency dla `planned_*`, relacje `origin_station`/`destination_station`, `active_arrivals_count`, pełna lista `trains[]`, historia `7–14` dni) |
| `src/plk_monitor/site_publish.py` | `DONE` | Bezpieczna publikacja dokładnie 4 plików z `site_dist/` na `gh-pages` (walidacja top-level kluczy `stats.json`, blokada `-` w `remote_url`, redakcja błędów `git`, `--dry-run`) |

### Testy (`tests/`, 15 modułów testowych + `conftest.py`, 181 testów)
| Moduł | Status | Uwagi |
|---|---|---|
| `tests/conftest.py` | `DONE` | Wspólne fixtures testowe |
| `tests/unit/test_rate_limiter.py` | `DONE` | `5` testów PASS |
| `tests/unit/test_scheduler.py` | `DONE` | `4` testy PASS |
| `tests/unit/test_http_retry.py` | `DONE` | `7` testów PASS |
| `tests/unit/test_cache_stale.py` | `DONE` | `3` testy PASS |
| `tests/unit/test_alert_dedup.py` | `DONE` | `6` testów PASS (w tym izolacja cooldownu per kurs na jednej stacji) |
| `tests/unit/test_security_redaction.py` | `DONE` | `3` testy PASS (w tym redakcja wyjątków i CRLF w `_ConsoleFormatter`) |
| `tests/unit/test_config_validation.py` | `DONE` | `15` testów PASS (w tym domyślny harmonogram `10:00`) |
| `tests/unit/test_ssrf_guard.py` | `DONE` | `66` testów PASS (w tym blokada `\` i portów innych niż `443`) |
| `tests/unit/test_api_contract.py` | `DONE` | `8` testów PASS (w tym `_safe_bool`, przesuwanie godzin w `MockPlkApiClient` i `origin_station`/`destination_station` w `/schedules`) |
| `tests/unit/test_daily_report.py` | `DONE` | `6` testów PASS (deduplikacja kursów, wykluczenie `Scheduled`, `10:00` CET/CEST i `23:15`, catch-up `00:00–02:00`) |
| `tests/unit/test_site_export.py` | `DONE` | `24` testów PASS (deduplikacja kursów i rewizji, usuwanie i brak fałszywych odjazdów/przyjazdów na stacjach końcowych/początkowych, wzbogacanie ze `schedule_metadata` + relacje, próg `5` min, brak sieci, `mode=ro`, `network_stats`, CLI `--demo`) |
| `tests/unit/test_site_publish.py` | `DONE` | `20` testów PASS (w tym allowlista top-level kluczy `stats.json` i blokada `-` w URL) |
| `tests/integration/test_api_status_health.py` | `DONE` | `6` testów PASS (w tym nagłówki bezpieczeństwa HTTP) |
| `tests/integration/test_poller_e2e.py` | `DONE` | `5` testów PASS (w tym niepełna paginacja bez awansu kursora i `prune_old_records`) |
| `tests/integration/test_demo_cli.py` | `DONE` | `3` testy PASS (`--demo --once --generate-daily-report` tworzący wyłącznie `stats.json`, exit `2`, ASGI lifespan) |

### Fixtures, konfiguracja, CI, Docker i Warstwa WWW
| Element | Status | Uwagi |
|---|---|---|
| `fixtures/*.json` (9 plików) | `DONE` | `data_version_v1/v2`, `operations_normal/delayed/empty_delta/statistics`, `error_410/429/503` (oparte o stacje `33506`, `80416`, `83501`) |
| `pyproject.toml`, `.env.example`, `.gitignore` | `DONE` | Zależności bez `Pillow`; `.env`, `data/`, `output/` wykluczone przez `.gitignore` |
| `config.yaml` | `DONE` | 6 stacji zweryfikowanych w żywym `GET /api/v1/dictionaries/stations` (wszyscy przewoźnicy): `80416` (`Kraków Główny`), `80630` (`Tarnów`), `83410` (`Jasło`), `83501` (`Krosno`), `82669` (`Rzeszów Główny`), `33506` (`Warszawa Zachodnia`) |
| `.gitleaks.toml` | `DONE` | Reguły + allowlisty (`.env.example`, `BLUEPRINT.md`, `tests/`, `site_dist/stats.json` `route_key`) |
| `.github/workflows/ci.yml` | `DONE` | `lint-type-test` (`ruff`, `mypy`, `pytest`), `secret-scan` (`gitleaks`), `docker-build-check` |
| `.github/workflows/live_monitor.yml` | `DONE` | Automatyzacja LIVE: `cron: "11,41 * * * *"` (poza szczytem kolejki) + `workflow_dispatch`, efemeryczny `GIT_CONFIG_VALUE_0` (bez zapisu `GITHUB_TOKEN` do `~/.gitconfig`), retencja 30d + `PRAGMA integrity_check` przed zapisem `actions/cache`, publikacja `gh-pages` wg `config.yaml` (`10:00 Europe/Warsaw`) z reużyciem `is_daily_report_due`; `should_record` zapobiega blokowaniu planowanej publikacji przez ręczny `force_publish` przed wyznaczoną godziną |
| `Dockerfile`, `.dockerignore`, `docker-compose.yml` | `DONE` | Multi-stage `python:3.12-slim`, non-root `UID 10001`, `read_only: true`, `cap_drop: ALL`, port bindowany na `127.0.0.1:8000`, `tmpfs /tmp`, wolumeny `plk_data`/`plk_output`, profile `demo` i `live` |
| `site_dist/index.html`, `styles.css`, `app.js`, `stats.json` | `DONE` | Statyczna ciemna tablica dworcowa (ścisłe CSP + `no-referrer`, zero `innerHTML`/`eval`, cache-busting `?v=20261219-1`): klikalna mapa SVG + `ZKA Krosno → Zagórz`, kafelki KPI, sekcja `network_stats`, karty stacji ze skrótami `Przyjazdy`/`Odjazdy` (`Przyjazdy` po lewej, `Odjazdy` po prawej) i precyzyjnymi etykietami okna, dedykowany widok stacji (`?station=...&tab=...`) z dynamicznym nagłówkiem/pigułką (`station-board-kicker`, `station-window-pill`), relacją `skąd → dokąd`, wykluczaniem syntetycznych odjazdów/przyjazdów na stacjach końcowych/początkowych, duży dwudzielny przełącznik `Przyjazdy / Odjazdy`, okno **najbliższej godziny** z fallbackiem do **najbliższych 5 kursów do końca bieżącej doby** (bez przechodzenia na następną dobę), ładowanie po `5` pozycji, auto-odświeżanie co `30 s`, wykres trendu 14d z tooltipami i całkowitymi podziałkami osi Y, linki w stopce |

---

## 2. Wyniki ostatnich weryfikacji (2026-12-19)

| Komenda / Bramka | Status | Dokładny wynik |
|---|---|---|
| `ruff check .` (`G11`) | `PASS` | `All checks passed!` (exit `0`) |
| `ruff format --check .` (`G11`) | `PASS` | `35 files already formatted` (exit `0`) |
| `mypy src/` (`G11`) | `PASS` | `Success: no issues found in 18 source files` (exit `0`) |
| `pytest -v` (pełna macierz) | `PASS` | `181 passed, 1 warning` (`StarletteDeprecationWarning` w `fastapi/testclient.py`) |
| `python -m plk_monitor.site_publish --dry-run` | `PASS` | `Dry-run OK (not pushed): app.js, index.html, stats.json, styles.css -> origin/gh-pages` |
| Weryfikacja w przeglądarce (`site_dist/`, desktop `1280x900` + mobile `375x812`) | `PASS` | `0` błędów konsoli i sieci (`4/4` HTTP `200`), `0` poziomego przepełnienia; działające filtrowanie mapką SVG, filtr problemów, odznaki przewoźników, widok tablic przyjazdów/odjazdów stacyjnych (wcześniejszy katalog składów Tarnów z `fede59e`/`901495f` został zastąpiony i usunięty w `2f53bef`), baner `>30h`, `0` użyć `innerHTML`/`eval` |
| GitHub Actions CI (`.github/workflows/ci.yml`) | `PASS (CI)` | Zielone (`lint-type-test`, `secret-scan`, `docker-build-check`) |
| `G1` (`gitleaks`) | `PASS (CI) / BRAK BINARKI LOKALNIE` | Zielone w CI (`gitleaks/gitleaks-action@v2`); lokalnie brak CLI `gitleaks` |
| `G2` (`git check-ignore`) | `PASS` | `.env`, `data/*.db`, `output/` ignorowane przez `.gitignore`; `.env.example` ma puste `PLK_API_KEY=` |
| `G3`–`G9` (bezpieczeństwo, redakcja logów, TLS >= 1.2, SSRF, retry, kwota, `/status`, `/health`) | `PASS` | Zweryfikowane w ramach `pytest -v` (`test_security_redaction.py`, `test_config_validation.py`, `test_ssrf_guard.py`, `test_http_retry.py`, `test_api_status_health.py`, `test_poller_e2e.py`, `test_demo_cli.py`) |
| `G10` (`Dockerfile` & `docker-compose.yml`) | `PASS (CI build) / DO DOMKNIĘCIA LOKALNIE` | `docker build` przechodzi w CI (`docker-build-check`); lokalnie brak CLI `docker` do weryfikacji runtime `docker compose --profile demo` (`UID 10001`, `read_only`, `/health`) |
| Live PKP PLK API + Swagger v1 | `PASS` | Zweryfikowane `/swagger/v1/swagger.json`, `/data-version`, `/dictionaries/stations`, `/dictionaries/carriers`, `/operations`, `/operations/statistics` oraz ręczne przebiegi `Live Monitor & Pages Publish` (`#3`–`#7` `PASS`) |

---

## 3. Co pozostaje do domknięcia

- **Weryfikacja automatycznego harmonogramu `schedule` w GitHub Actions:** sekret `PLK_API_KEY` jest już skonfigurowany i ręczne uruchomienia `workflow_dispatch` (`#3`–`#7`) zakończyły się sukcesem; cron przesunięto na minuty poza szczytem kolejki (`11,41 * * * *`), naprawiono błąd zapisu `last_site_publish_date` po ręcznym `force_publish` i zmieniono porę dziennej publikacji na `10:00 Europe/Warsaw`. Pozostaje potwierdzić w zakładce Actions pierwsze automatyczne uruchomienie `Scheduled` oraz że `main` jest ustawiony jako `Default branch`.
- **Lokalna / docelowa weryfikacja runtime `docker compose` (`G10`):** CI weryfikuje sam build obrazu (`docker build -t plk-monitor:ci .`), natomiast pełny test uruchomienia `docker compose --profile demo` / `--profile live` (`id -u == 10001`, `read_only: true`, zapis SQLite WAL i `stats.json` na wolumenach, `/health`) pozostaje do wykonania na hoście z uruchomionym Dockerem.
- **Soak test 24h na żywym API i tag wydania:** obserwacja pracy ciągłej pod realnym ruchem (w tym ewentualnych odpowiedzi `HTTP 410 Gone` / `429 Retry-After` oraz automatycznej publikacji `gh-pages` o `10:00 Europe/Warsaw`) i utworzenie tagu wydania (np. `v0.1.0-mvp`).
- **Zależność `fastapi/testclient.py` (`StarletteDeprecationWarning`):** kosmetyczne ostrzeżenie z zewnętrznego pakietu przy użyciu `httpx` w testach — do weryfikacji przy przyszłej aktualizacji `fastapi`/`starlette`.
- **Znane ograniczenia eksportu WWW:** baza nie zapisuje trybu — `demo_mode` w `stats.json` pochodzi z ustawień/flagi `--demo` w momencie eksportu, dlatego rozdzielono domyślne pliki `data/monitor_demo.db` i `data/monitor_live.db`. Lista `trains[]` w `stats.json` eksportuje wszystkie unikalne kursy dnia bez ucinania, a przeglądarka filtruje tablicę stacyjną do **najbliższej godziny** (z fallbackiem do najbliższych `5` kursów do końca bieżącej doby, jeśli w najbliższej godzinie nie ma połączeń) i ładuje wiersze progresywnie po `5` pozycji.

---

Zasada dla agentów: na starcie sesji przeczytaj `STATUS.md`,
na końcu zaktualizuj go o wykonane zmiany i wyniki testów.
