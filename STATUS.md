# Status projektu: PKP PLK Train Delay & Punctuality Monitor

- **Data aktualizacji:** 2026-12-18
- **Obecny etap:** **MVP Core Complete, Live API Verified, Multi-Train Storage, National `network_stats` & GitHub Actions LIVE Automation Ready** — wdrożono `18` modułów źródłowych `src/plk_monitor/`, `15`-modułową macierz testów `tests/` (`12` unit + `3` integration, `162` testów), `9` fixtures w `fixtures/`, konteneryzację (`Dockerfile`, `docker-compose.yml`, `.dockerignore`), repozytorium Git (`main` + `gh-pages`), weryfikację 6 stacji w żywym API PKP PLK (Małopolska, Podkarpacie / Kraków–Krosno i Warszawa Zachodnia, bez filtra `IC` — wszyscy przewoźnicy), klucz unikalności `delay_snapshots` z `(schedule_id, order_id)` + bezpieczną migrację schematu, wzbogacanie numerów/nazw pociągów i przewoźników z `/api/v1/schedules` (cache 1×/dzień w SQLite), statystykę krajową `network_stats` z `/api/v1/operations/statistics` oraz automatyczny workflow `.github/workflows/live_monitor.yml`. Lokalne bramki jakości (`ruff check .`, `ruff format --check .`, `mypy src/`, `pytest -v`, `site_publish --dry-run`) przechodzą.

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
| `config.yaml` | `DONE` | Wszystkie 6 stacji zweryfikowane przez żywe `GET /api/v1/dictionaries/stations` (bez filtra `carrier_code: "IC"` — wszyscy przewoźnicy): `80416` (`Kraków Główny`), `80630` (`Tarnów`), `83410` (`Jasło`), `83501` (`Krosno`), `82669` (`Rzeszów Główny`), `33506` (`Warszawa Zachodnia`) |
| `.gitleaks.toml` | `DONE` | Poprawione reguły i allowlisty (`^\.env\.example$`, `^BLUEPRINT\.md$`, `^tests/`, `site_dist/stats.json` `route_key`) — CI `secret-scan` zielone |
| `.github/workflows/ci.yml` | `DONE` | Poprawiony workflow (`lint-type-test`, `secret-scan`, `docker-build-check`) — zielony w GitHub Actions CI |
| `.github/workflows/live_monitor.yml` | `DONE` | Automatyzacja LIVE: cron co 30 min (`*/30 * * * *`, ~3 zapytania/cykl, ~145/d i ~6/h, poniżej limitów `90/h` i `900/d`) + `workflow_dispatch`; klucz wyłącznie z `secrets.PLK_API_KEY`; osobna baza `data/monitor_live.db` utrwalana przez `actions/cache` (z `PRAGMA wal_checkpoint(TRUNCATE)`, bez dotykania `main`); po `23:15 Europe/Warsaw` eksport `site_export` (`demo_mode: false`), publikacja wyłącznie 4 plików na `gh-pages` przez `site_publish.py` oraz odczyt/zapis `last_site_publish_date` przez `SqliteStorage.get_poller_state`/`set_poller_state` (`poller_state.state_key`/`state_value`) |
| `Dockerfile`, `.dockerignore` | `DONE` | Multi-stage `python:3.12-slim`, non-root `UID 10001`, `HEALTHCHECK`, `uvicorn --workers 1 --no-server-header` |
| `docker-compose.yml` | `DONE` | `read_only: true`, `cap_drop: ALL`, `tmpfs /tmp`, wolumeny `plk_data`/`plk_output`, profile `demo` i `live` |
| Git (`.git`, gałąź `main`) | `DONE` | Repo na gałęzi `main` (`origin` GitHub); `.env`, `data/`, `output/` wykluczone przez `.gitignore` |

### Warstwa WWW — Krok 1 (`site_dist/`)
| Element | Status | Uwagi |
|---|---|---|
| `site_dist/index.html` | `DONE` | Przemeblowany interfejs ciemnej tablicy dworcowej (ostre krawędzie, wysoki kontrast, ścisłe `Content-Security-Policy`); usunięto generator paragonu i nagłówki o „kradzieży czasu”, brak osobnej tabeli odwołań (odwołania wyłącznie jako status i drobny licznik w statystykach); wyeksponowany monitorowany rejon (Małopolska, Podkarpacie — w tym kierunek Kraków–Krosno z odcinkiem ZKA do Zagórza — oraz Warszawa Zachodnia, wszyscy przewoźnicy), narożna mapka schematyczna SVG, 4 kafelki KPI, panel statystyki krajowej (`network_stats`), jednolita tablica kursów z filtrami i przyciskami „Szczegóły” (w tym szybki podgląd `IC Wetlina` i `IC Bieszczady`), modal ze składem pociągu na torze (SVG), wykres trendu oraz metodologia i wyraźne zastrzeżenie o prywatnym, niezależnym projekcie na samym dole strony |
| `site_dist/styles.css` | `DONE` | Czysty CSS bez frameworków i zewnętrznych zależności: estetyka ciemnej tablicy dworcowej z ostrymi krawędziami i wysokim kontrastem, reguła `[hidden] { display: none !important; }`, warianty odznak przewoźników (`IC`/`PR`/`KMŁ`/regionalni + neutralny fallback `brak przewoźnika`), układ narożnej mapki SVG, jednolita tablica kursów, modal z poziomym przewijaniem składu SVG na mniejszych ekranach, pełna responsywność desktop i mobile |
| `site_dist/app.js` | `DONE` | Czysty JS; wyłącznie `textContent` / `createElement` / `createElementNS` (zero `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval`); interaktywna narożna mapka SVG (6 węzłów + odcinek ZKA `Krosno → Zagórz` i filtrowanie po kliknięciu węzła), obsługa `network_stats` i odznak przewoźników z bezpiecznymi fallbackami, modal „Szczegóły” z pełnym katalogiem **28 pociągów PKP Intercity ze stacji Tarnów** (szablon 13.12.2026–13.03.2027, w tym `IC Wetlina`, `IC Bieszczady`, `IC Bieszczady Bis` jako 2×2-członowe SZT + `ZKA Krosno → Zagórz`, `IC Malinowski`, `EIP Pendolino` 7 członów, `IC Wawel`/`Galicja`/`Cracovia`/`Ursa`/`Carpatia` itd.), dokładne rysowanie typu trakcji (`locomotive`/`dmu`/`emu`), dokładnej liczby i kolejności wagonów/członów, klas (`1`, `1/2`, `2`, `BAR`, `BAR/2`, `WL`, `BC`), udogodnień (`AC`, `Wi-Fi`, `230V`, `USB`, `Rower`, `PRN`, `BAR`, `Cisza`, `Rodzina`, `COMBO`) i stref `CZĘŚĆ KOLEJOWA` / `ODCINEK ZKA`, jawny komunikat „Brak zdefiniowanego zestawienia składu w katalogu” (zero zmyślonych wagonów dla pociągów spoza katalogu) oraz pasek nieaktualnych danych `>30h` |
| `site_dist/stats.json` | `DONE` | Bez zmian (dokładnie 4 pliki w `site_dist/` wymagane przez `site_publish.py`): zawiera `methodology.monitored_scope`, `network_stats`, `routes[]`, `trains[]` i `history` |

### Warstwa WWW — Krok 2 (eksporter SQLite → JSON)
| Element | Status | Uwagi |
|---|---|---|
| `src/plk_monitor/site_export.py` | `DONE` | `build_site_stats()` (czysta funkcja nad `sqlite3.Connection`) i `export_site_stats()` (połączenie `mode=ro` + `PRAGMA query_only`, zapis atomowy `*.tmp` → `os.replace`); CLI `python -m plk_monitor.site_export [--demo] [--output] [--date] [--days 7-14]`; nie importuje klienta API, `quota` ani klucza API; `DailyStats`/`daily_stats.py`/`main.py`/`config.yaml`/`.env` bez zmian |
| Format `stats.json` | `DONE` | `schema_version`, `demo_mode`, `generated_at_utc`, `operating_date`, `methodology` (próg `5` min, liczba stacji i tras, jednostka = unikalny kurs/dzień), `summary` (kursy, punktualne, opóźnione, odwołane, %, średnie i maks. opóźnienie, osobno `total_snapshots`), `routes` (wszystkie aktywne trasy), `history` (okno `7–14` dni, tylko dni obecne w bazie) |
| Definicja unikalnego kursu | `DONE` | Klucz: `route_key + operating_date + schedule_id + order_id`; o statusie i opóźnieniu decyduje **ostatni** zapis kursu; odwołane wchodzą do mianownika punktualności, ale nie do średniej/maks.; wczesne przyjazdy liczone jako `0` min; brak danych = `null` (nie fałszywe `0`) |
| `tests/unit/test_site_export.py` | `DONE` | `15` testów PASS: deduplikacja zapisów, rozróżnianie `schedule_id`/`order_id`, próg `5` vs `6` min, odwołane, wczesne przyjazdy, pusta baza (`null`), pełna lista tras, liczba stacji, trasy nieaktywne, okno historii i luki, zakres `--days`, brak sieci (`socket.connect` zablokowany), połączenie tylko do odczytu, brak/`:memory:` DB, CLI e2e `--demo` |

### Warstwa WWW — Krok 3 (publikacja na GitHub Pages `gh-pages`)
| Element | Status | Uwagi |
|---|---|---|
| Pasek nieaktualnych danych (`site_dist/`) | `DONE` | `#stale-banner` w `index.html` / `styles.css` / `app.js` (renderowany wyłącznie przez `textContent`); ukryty dla świeżych danych, widoczny gdy `generated_at_utc` jest starsze niż `30` godz. lub niepoprawne |
| `src/plk_monitor/site_publish.py` | `DONE` | CLI `python -m plk_monitor.site_publish [--site-dir] [--branch gh-pages] [--remote origin] [--dry-run]`; twardo blokuje publikację, jeśli w `site_dist/` znajduje się cokolwiek poza `index.html`, `styles.css`, `app.js`, `stats.json` (np. `.env`, `*.db`, `config.yaml`, logi, podkatalogi, symlinki), brakuje pliku, plik jest pusty lub `stats.json` jest niepoprawny; blokuje `main`/`master`; buduje jednokomitowy obraz w izolowanym katalogu tymczasowym bez dotykania `main` i bez odpalania CI |
| `tests/unit/test_site_publish.py` | `DONE` | `18` testów PASS: akceptacja dokładnie 4 plików, twarde blokady dla `.env`/`*.db`/`config.yaml`/`*.log`/podkatalogów/braków/pustych plików/błędnego JSON, blokada `main`/`master`, publikacja bez dotykania `main`, `--dry-run`, kody wyjścia CLI |

---

## 2. Wyniki ostatnich weryfikacji (2026-12-18)

| Komenda / Bramka | Status | Dokładny wynik |
|---|---|---|
| `ruff check .` (`G11`) | `PASS` | `All checks passed!` (exit `0`, po przemeblowaniu `site_dist/`) |
| `ruff format --check .` (`G11`) | `PASS` | `35 files already formatted` (exit `0`) |
| `mypy src/` (`G11`) | `PASS` | `Success: no issues found in 18 source files` (exit `0`) |
| `pytest -v` (pełna macierz) | `PASS` | `162 passed, 1 warning in 13.13s` (`StarletteDeprecationWarning` w `fastapi/testclient.py`) |
| `python -m plk_monitor.site_publish --dry-run` | `PASS` | `Dry-run OK (not pushed): app.js, index.html, stats.json, styles.css -> origin/gh-pages (operating_date=2026-12-18)` (dokładnie 4 pliki w `site_dist/`, `.env` i limity API bez zmian) |
| Weryfikacja w przeglądarce (katalog 28 składów Tarnów i modal „Szczegóły” `site_dist/`, desktop `1280x900`) | `PASS` | `0` błędów konsoli, strony i sieci (`4/4` HTTP `200`); `#catalog-preview-select` zawiera `28` pociągów z plakatu Tarnów; `IC Wetlina` wyświetla SZT `4` człony (`1, 2, 11, 12`) z podziałem `CZĘŚĆ KOLEJOWA` / `ODCINEK ZKA · KROSNO → ZAGÓRZ`, ikonami udogodnień (`USB`, `Wi-Fi`, `AC`, `PRN`, `Rower`) i zastrzeżeniem szablonowości; `IC 1300 MALINOWSKI` wyświetla lokomotywę + `4` wagony (`9, 8, 7, 6`) z realnym opóźnieniem `+22 min`; `EIP Pendolino` wyświetla EZT `7` członów (`1–7`); dla kursów spoza katalogu (`KMŁ 33402 SKA3` i `REG 30512 BIESZCZADY`) wyświetla się wyłącznie jawny komunikat „Brak zdefiniowanego zestawienia składu w katalogu” (`0` zmyślonych wagonów SVG, z zachowaniem informacji korytarzowej ZKA dla Krosna); skan DOM potwierdził `0` użyć `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval` |
| Weryfikacja w przeglądarce (nowy interfejs tablicy dworcowej `site_dist/`, desktop `1280x900` + mobile `375x812`) | `PASS` | `0` błędów konsoli, strony i sieci (`4/4` HTTP `200`); `0` poziomego przepełnienia na desktopie i telefonie; usunięty generator paragonu i nagłówki o „kradzieży czasu”, brak osobnej tabeli odwołań; działające filtrowanie z narożnej mapki SVG (`Kraków Gł.` → `1/3`, reset `#map-reset-btn` → `3/3`), filtr problemów (`2/3`), odznaki przewoźników (`PR`/`IC`/`KMŁ`/`brak przewoźnika`), modal „Szczegóły” dla `REG 30512 BIESZCZADY` i `IC Wetlina` ze składem SVG na torze, ikonami udogodnień, poziomym przewijaniem na mobile i sekcją `ZKA Krosno → Zagórz` oraz metodologia i zastrzeżenie na samym dole strony; skan DOM potwierdził `0` użyć `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval` |
| Weryfikacja w przeglądarce (Rewizja UI `site_dist/`, desktop `1280x900` + mobile `375x812`) | `PASS` | `0` błędów konsoli i sieci (`4/4` HTTP `200`); `0` poziomego przepełnienia w obu widokach; pasek statusu z `TRYB DEMO`, datą aktualizacji i dyskretnym zastrzeżeniem; filtr „Tylko opóźnione lub odwołane” (`3/3` ↔ `2/3`), wybór trasy aktualizuje podświetlenie i `<canvas>` paragonu; metodologia na samym spodzie `<main>` nad `<footer>`, wyraźny blok `ZASTRZEŻENIE` w stopce; po inspekcji mobilnej wyłączono `sticky` dla `.top-banner` przy `<=600px`; skan `site_dist/index.html` i `site_dist/app.js` potwierdził `0` użyć `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval` |
| Weryfikacja w przeglądarce (Krok 2 fix + Krok 3 pasek `>30h`) | `PASS` | `POZ-WRO-TLK53102` wyświetla `ODWOŁANY` i `"Brak kursów nieodwołanych (brak opóźnienia do policzenia)"`; `#stale-banner` ukryty przy świeżym `stats.json` i widoczny z komunikatem `"Uwaga: dane są nieaktualne ... (ponad 30 godz., ...)"` dla daty starszej niż 30h; `0` błędów konsoli i sieci |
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
| Demo report CLI (`--demo --once --generate-daily-report`) | `PASS` | Wygenerowano świeży `output/daily_stats/2026-12-17/stats.json` (`generated_at_utc: 2026-12-17T21:26:43Z`, `total_runs: 3`, bez zapytań do żywego API) i skopiowano do `site_dist/stats.json` |
| Weryfikacja Kroku 2 w przeglądarce (`site_dist/` + syntetyczna baza 11 dni) | `PASS` | Baner `TRYB DEMO` (`demo_mode: true`) / `TRYB LIVE` (`false`), 4 kafelki zgodne z JSON, wykres SVG (3 wskaźniki, luki dni bez interpolacji, 1 punkt + komunikat przy 1 dniu), metodologia, filtr tras, paragon PNG (pobranie `paragon-opoznienia-WAW-KRK-IC1300-2026-12-17.png`); sonda XSS `<img src=x onerror=alert(1)>` wyświetlona jako zwykły tekst (`0` elementów `<img>`, brak `alert`) |
| Weryfikacja `site_dist/` (HTTP + bezpieczeństwo DOM, Krok 1) | `PASS` | Lokalny `http.server` zwrócił `200` dla `/`, `/styles.css`, `/app.js`, `/stats.json`; skan `site_dist/index.html` i `site_dist/app.js` wykazał `0` użyć `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`/`eval` |

---

## 3. Co pozostaje do domknięcia

- **Uruchomienie automatyzacji LIVE w GitHub Actions:** dodać sekret `PLK_API_KEY` w ustawieniach repozytorium (`Settings → Secrets and variables → Actions`), wypchnąć zmiany na `main` i uruchomić pierwszy testowy przebieg `Live Monitor & Pages Publish` (`workflow_dispatch`).
- **Lokalna / docelowa weryfikacja runtime `docker compose` (`G10`):** CI weryfikuje sam build obrazu (`docker build -t plk-monitor:ci .`), natomiast pełny test uruchomienia `docker compose --profile demo` / `--profile live` (`id -u == 10001`, `read_only: true`, zapis SQLite WAL i kart PNG na wolumenach, `/health`) pozostaje do wykonania na hoście z uruchomionym Dockerem.
- **Soak test 24h na żywym API i tag wydania:** obserwacja pracy ciągłej pod realnym ruchem (w tym ewentualnych rzeczywistych odpowiedzi `HTTP 410 Gone` / `429 Retry-After` oraz automatycznego generowania raportu o `23:15 Europe/Warsaw`) oraz utworzenie tagu wydania (np. `v0.1.0-mvp`).
- **Zależność `fastapi/testclient.py` (`StarletteDeprecationWarning`):** kosmetyczne ostrzeżenie z zewnętrznego pakietu przy użyciu `httpx` w testach — do weryfikacji przy przyszłej aktualizacji `fastapi`/`starlette`.
- **Znane ograniczenia eksportu WWW:** (1) baza nie zapisuje trybu — `demo_mode` w `stats.json` pochodzi z ustawień/flagi `--demo` w momencie eksportu, dlatego rozdzielono domyślne pliki `data/monitor_demo.db` i `data/monitor_live.db`; (2) lista `trains[]` w `stats.json` jest przycinana do `250` najważniejszych kursów (najpierw odwołane i najbardziej opóźnione) dla szybkości ładowania strony, natomiast `summary`, `routes[]` i `history` zawsze agregują 100% wszystkich unikalnych kursów zapisanych w SQLite.

---

Zasada dla agentów: na starcie sesji przeczytaj `STATUS.md`,
na końcu zaktualizuj go o wykonane zmiany i wyniki testów.
