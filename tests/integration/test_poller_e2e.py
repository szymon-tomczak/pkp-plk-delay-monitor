"""Integration tests for PollerService E2E: 429/5xx fallback, quota exhaustion, and restart."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from plk_monitor.alerts import AlertEngine
from plk_monitor.api_contract import LivePlkApiClient
from plk_monitor.cache import InMemoryTTLCache
from plk_monitor.config import Settings, TrackedRouteConfig
from plk_monitor.http_client import ResilientHttpClient
from plk_monitor.main import PollerService
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.scheduler import AdaptiveScheduler, PollingMode
from plk_monitor.storage import SqliteStorage
from plk_monitor.web import create_app


def _make_live_settings(tmp_path: Path, fixtures_dir: Path, db_path: Path) -> Settings:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  demo_mode: false\n", encoding="utf-8")
    return Settings(
        DEMO_MODE=False,
        CONFIG_FILE=cfg,
        FIXTURES_DIR=fixtures_dir,
        PLK_API_KEY=SecretStr("integration_test_live_api_key_9999"),
        DATABASE_URL=f"sqlite:///{db_path.as_posix()}",
        CACHE_TTL_SECONDS=60,
        MAX_RETRIES=2,
        RETRY_BACKOFF_BASE_SECONDS=0.5,
        RETRY_BACKOFF_CAP_SECONDS=5.0,
        RETRY_AFTER_MAX_SECONDS=60,
        ALERT_DELAY_THRESHOLD_MINUTES=15,
        ALERT_COOLDOWN_MINUTES=60,
        tracked_routes=[
            TrackedRouteConfig(
                route_id="WAW-KRK-IC1300",
                train_number="IC 1300",
                carrier_code="IC",
                station_id="33506",
                station_name="Warszawa Centralna -> Krakow Glowny",
                schedule_id="1300",
                order_id="9001300",
            ),
            TrackedRouteConfig(
                route_id="GDN-WAW-EIP3500",
                train_number="EIP 3500",
                carrier_code="IC",
                station_id="80416",
                station_name="Gdansk Glowny -> Warszawa Centralna",
                schedule_id="3500",
                order_id="9003500",
            ),
            TrackedRouteConfig(
                route_id="POZ-WRO-TLK53102",
                train_number="TLK 53102",
                carrier_code="IC",
                station_id="83501",
                station_name="Poznan Glowny -> Wroclaw Glowny",
                schedule_id="53102",
                order_id="9053102",
            ),
        ],
    )


def _load_fixture(project_root: Path, name: str) -> dict[str, object]:
    return dict(json.loads((project_root / "fixtures" / name).read_text(encoding="utf-8")))


@respx.mock
async def test_poller_e2e_429_and_5xx_burst_fallback_to_stale_if_error(
    tmp_path: Path,
    project_root: Path,
) -> None:
    db_path = tmp_path / "e2e.db"
    settings = _make_live_settings(tmp_path, project_root / "fixtures", db_path)
    storage = SqliteStorage(settings.DATABASE_URL)
    storage.initialize()
    storage.sync_tracked_routes(settings.tracked_routes)

    mono = [100.0]
    now = [datetime(2026, 12, 17, 8, 0, 0, tzinfo=UTC)]
    cache = InMemoryTTLCache(
        default_ttl_seconds=settings.CACHE_TTL_SECONDS,
        monotonic_fn=lambda: mono[0],
        utc_now_fn=lambda: now[0],
    )
    budgeter = DualWindowBudgeter.from_settings(storage.connection, settings, now_fn=lambda: now[0])
    scheduler = AdaptiveScheduler.from_settings(settings)
    alerts = AlertEngine.from_settings(settings, storage=storage, now_fn=lambda: now[0])

    dv_v2 = _load_fixture(project_root, "data_version_v2.json")
    ops_delayed = _load_fixture(project_root, "operations_delayed.json")
    err_429 = _load_fixture(project_root, "error_429.json")
    err_503 = _load_fixture(project_root, "error_503.json")

    dv_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        side_effect=[
            httpx.Response(200, json=dv_v2),
            httpx.Response(200, json=dv_v2),
            httpx.Response(429, json=err_429, headers={"Retry-After": "1"}),
            httpx.Response(429, json=err_429, headers={"Retry-After": "1"}),
            httpx.Response(429, json=err_429, headers={"Retry-After": "1"}),
            httpx.Response(503, json=err_503),
            httpx.Response(503, json=err_503),
            httpx.Response(503, json=err_503),
        ]
    )
    ops_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/operations").mock(
        return_value=httpx.Response(200, json=ops_delayed)
    )

    async def fake_sleep(_: float) -> None:
        return None

    async with ResilientHttpClient(
        settings,
        budgeter,
        sleep_fn=fake_sleep,
        now_fn=lambda: now[0],
        uniform_fn=lambda lo, hi: lo,
    ) as http:
        provider = LivePlkApiClient(http, storage=storage, tracked_routes=settings.tracked_routes)
        poller = PollerService(
            settings,
            storage,
            cache,
            budgeter,
            scheduler,
            alerts,
            provider,
            now_fn=lambda: now[0],
        )
        app = create_app(
            settings,
            storage,
            cache,
            budgeter=budgeter,
            scheduler=scheduler,
            now_fn=lambda: now[0],
        )
        client = TestClient(app)

        # Tick 1: Two-Call succeeds (data-version + operations)
        r1 = await poller.poll_once()
        assert r1.outcome == "ok"
        assert r1.mode == PollingMode.TWO_CALL
        assert r1.snapshots_persisted == 3
        assert r1.alerts_triggered == 2  # IC 1300 (+22m) and TLK 53102 (Cancelled)
        assert dv_route.call_count == 1
        assert ops_route.call_count == 1

        # Tick 2: Unchanged dataVersion -> 1 HTTP call total
        mono[0] += 30.0
        now[0] += timedelta(seconds=30)
        r2 = await poller.poll_once()
        assert r2.outcome == "unchanged"
        assert dv_route.call_count == 2
        assert ops_route.call_count == 1

        # Tick 3 & 4: 429 burst then 503 burst -> cache preserved, stale-if-error served
        mono[0] += 90.0
        now[0] += timedelta(seconds=90)
        r3 = await poller.poll_once()
        assert r3.outcome == "upstream_error"

        mono[0] += 90.0
        now[0] += timedelta(seconds=90)
        r4 = await poller.poll_once()
        assert r4.outcome == "upstream_error"

        status_resp = client.get("/status")
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["stale"] is True
        assert body["data_status"] == "stale-if-error"
        assert body["last_updated"] == "2026-12-17T08:00:30Z"
        assert len(body["routes"]) == 3

    storage.close()


@respx.mock
async def test_quota_exhaustion_91st_hourly_and_901st_daily_zero_http_calls(
    tmp_path: Path,
    project_root: Path,
) -> None:
    db_path = tmp_path / "quota_exhaust.db"
    settings = _make_live_settings(tmp_path, project_root / "fixtures", db_path)
    storage = SqliteStorage(settings.DATABASE_URL)
    storage.initialize()
    storage.sync_tracked_routes(settings.tracked_routes)

    mono = [100.0]
    now = [datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)]
    cache = InMemoryTTLCache(
        default_ttl_seconds=60,
        monotonic_fn=lambda: mono[0],
        utc_now_fn=lambda: now[0],
    )
    budgeter = DualWindowBudgeter.from_settings(storage.connection, settings, now_fn=lambda: now[0])
    scheduler = AdaptiveScheduler.from_settings(settings)
    alerts = AlertEngine.from_settings(settings, storage=storage, now_fn=lambda: now[0])

    dv_v1 = _load_fixture(project_root, "data_version_v1.json")
    ops_normal = _load_fixture(project_root, "operations_normal.json")

    dv_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        return_value=httpx.Response(200, json=dv_v1)
    )
    ops_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/operations").mock(
        return_value=httpx.Response(200, json=ops_normal)
    )

    async with ResilientHttpClient(settings, budgeter, now_fn=lambda: now[0]) as http:
        provider = LivePlkApiClient(http, storage=storage, tracked_routes=settings.tracked_routes)
        poller = PollerService(
            settings,
            storage,
            cache,
            budgeter,
            scheduler,
            alerts,
            provider,
            now_fn=lambda: now[0],
        )
        app = create_app(
            settings,
            storage,
            cache,
            budgeter=budgeter,
            scheduler=scheduler,
            now_fn=lambda: now[0],
        )
        client = TestClient(app)

        # Warm cache with 2 requests (VERSION_CHECK + BASELINE_FETCH)
        warm = await poller.poll_once()
        assert warm.outcome == "ok"
        assert budgeter.get_status(now_utc=now[0]).hourly_used == 2

        # Burn remaining 88 hourly slots (reaching 90/90)
        for _ in range(88):
            budgeter.acquire(RequestPurpose.VERSION_CHECK, now_utc=now[0])
        assert budgeter.get_status(now_utc=now[0]).hourly_used == 90

        # Advance past 60s TTL -> 91st request must make ZERO HTTP calls
        calls_before = dv_route.call_count + ops_route.call_count
        mono[0] += 90.0
        now[0] += timedelta(seconds=90)
        exhausted_hourly = await poller.poll_once()
        assert exhausted_hourly.outcome == "quota_exhausted"
        assert dv_route.call_count + ops_route.call_count == calls_before

        # /status serves stale-if-error with preserved timestamp and 0 upstream calls
        resp = client.get("/status")
        assert resp.status_code == 200
        assert resp.json()["stale"] is True
        assert resp.json()["data_status"] == "stale-if-error"
        assert resp.json()["quota"]["hourly_used"] == 90
        assert dv_route.call_count + ops_route.call_count == calls_before

        # Now exhaust daily non-retry + retry quota to 900/900 across later hours
        for i in range(766):
            future_utc = datetime(2026, 12, 17, 11 + (i // 80), 0, 0, tzinfo=UTC)
            budgeter.acquire(RequestPurpose.VERSION_CHECK, now_utc=future_utc)
        for _r in range(44):
            future_utc = datetime(2026, 12, 17, 21, 0, 0, tzinfo=UTC)
            budgeter.acquire(RequestPurpose.RETRY, now_utc=future_utc)

        late_utc = datetime(2026, 12, 17, 22, 0, 0, tzinfo=UTC)
        assert budgeter.get_status(now_utc=late_utc).daily_used == 900

        calls_before_daily = dv_route.call_count + ops_route.call_count
        exhausted_daily = await poller.poll_once(now_utc=late_utc)
        assert exhausted_daily.outcome == "quota_exhausted"
        assert dv_route.call_count + ops_route.call_count == calls_before_daily

    storage.close()


@respx.mock
async def test_restart_recovery_persists_quota_cursor_and_alert_cooldown(
    tmp_path: Path,
    project_root: Path,
) -> None:
    db_path = tmp_path / "restart.db"
    settings = _make_live_settings(tmp_path, project_root / "fixtures", db_path)
    now = datetime(2026, 12, 17, 8, 0, 0, tzinfo=UTC)

    dv_v2 = _load_fixture(project_root, "data_version_v2.json")
    ops_delayed = _load_fixture(project_root, "operations_delayed.json")

    dv_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        return_value=httpx.Response(200, json=dv_v2)
    )
    ops_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/operations").mock(
        return_value=httpx.Response(200, json=ops_delayed)
    )

    # Run 1 before simulated process restart
    storage1 = SqliteStorage(settings.DATABASE_URL)
    storage1.initialize()
    storage1.sync_tracked_routes(settings.tracked_routes)
    cache1 = InMemoryTTLCache(default_ttl_seconds=60, utc_now_fn=lambda: now)
    budgeter1 = DualWindowBudgeter.from_settings(storage1.connection, settings, now_fn=lambda: now)
    scheduler1 = AdaptiveScheduler.from_settings(settings)
    alerts1 = AlertEngine.from_settings(settings, storage=storage1, now_fn=lambda: now)
    async with ResilientHttpClient(settings, budgeter1, now_fn=lambda: now) as http1:
        api1 = LivePlkApiClient(http1, storage=storage1, tracked_routes=settings.tracked_routes)
        poller1 = PollerService(
            settings,
            storage1,
            cache1,
            budgeter1,
            scheduler1,
            alerts1,
            api1,
            now_fn=lambda: now,
        )
        res1 = await poller1.poll_once()
        assert res1.outcome == "ok"
        assert res1.alerts_triggered == 2
    storage1.close()

    # Run 2 after simulated restart: cold InMemoryTTLCache, same SQLite DB
    later = now + timedelta(minutes=5)
    storage2 = SqliteStorage(settings.DATABASE_URL)
    storage2.initialize()
    storage2.sync_tracked_routes(settings.tracked_routes)
    cache2 = InMemoryTTLCache(default_ttl_seconds=60, utc_now_fn=lambda: later)
    budgeter2 = DualWindowBudgeter.from_settings(
        storage2.connection, settings, now_fn=lambda: later
    )
    assert budgeter2.get_status(now_utc=later).daily_used == 2
    assert storage2.get_poller_state("last_data_version") == dv_v2["dataVersion"]

    scheduler2 = AdaptiveScheduler.from_settings(settings)
    alerts2 = AlertEngine.from_settings(settings, storage=storage2, now_fn=lambda: later)
    async with ResilientHttpClient(settings, budgeter2, now_fn=lambda: later) as http2:
        api2 = LivePlkApiClient(http2, storage=storage2, tracked_routes=settings.tracked_routes)
        poller2 = PollerService(
            settings,
            storage2,
            cache2,
            budgeter2,
            scheduler2,
            alerts2,
            api2,
            now_fn=lambda: later,
        )
        # Same dataVersion -> rehydrates cache in 1 request, 0 /operations calls
        res2 = await poller2.poll_once()
        assert res2.outcome == "unchanged"
        assert dv_route.call_count == 2
        assert ops_route.call_count == 1
        assert budgeter2.get_status(now_utc=later).daily_used == 3

        # Re-evaluating delayed snapshots within 60m cooldown triggers 0 duplicate alerts
        snaps = storage2.get_snapshots_for_date("2026-12-17")
        dup_alerts = await alerts2.process_snapshots(snaps, now_utc=later)
        assert dup_alerts == []

    storage2.close()


@respx.mock
async def test_poller_e2e_multi_train_same_station_schedule_enrichment_and_network_stats(
    tmp_path: Path,
    project_root: Path,
) -> None:
    db_path = tmp_path / "multi_train_live.db"
    cfg_file = tmp_path / "live_config.yaml"
    cfg_file.write_text("app:\n  demo_mode: false\n", encoding="utf-8")
    settings = Settings(
        DEMO_MODE=False,
        CONFIG_FILE=cfg_file,
        FIXTURES_DIR=project_root / "fixtures",
        PLK_API_KEY=SecretStr("super-secret-live-key-9876543210"),
        DATABASE_URL=f"sqlite:///{db_path.as_posix()}",
        DAILY_STATS_OUTPUT_DIR=tmp_path / "daily_stats",
        tracked_routes=[
            TrackedRouteConfig(
                route_id="ST-80416",
                train_number="Krakow Glowny",
                station_id="80416",
                station_name="Kraków Główny",
            )
        ],
    )
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)

    schedules_payload = {
        "routes": [
            {
                "scheduleId": 2027,
                "orderId": 1001,
                "name": "BIESZCZADY",
                "carrierCode": "PR",
                "nationalNumber": "30512",
                "commercialCategorySymbol": "REG",
            },
            {
                "scheduleId": 2027,
                "orderId": 1002,
                "name": None,
                "carrierCode": "KMŁ",
                "nationalNumber": "33402",
                "commercialCategorySymbol": "SKA3",
            },
        ]
    }
    ops_payload = {
        "generatedAt": "2026-12-17T10:00:00Z",
        "dataVersion": "dv-multi-1",
        "pagination": {"page": 1, "pageSize": 2500, "hasNextPage": False},
        "trains": [
            {
                "scheduleId": 2027,
                "orderId": 1001,
                "operatingDate": "2026-12-17",
                "trainStatus": "P",
                "stations": [
                    {"stationId": 80416, "arrivalDelayMinutes": 12, "departureDelayMinutes": 14}
                ],
            },
            {
                "scheduleId": 2027,
                "orderId": 1002,
                "operatingDate": "2026-12-17",
                "trainStatus": "P",
                "stations": [
                    {"stationId": 80416, "arrivalDelayMinutes": 1, "departureDelayMinutes": 1}
                ],
            },
        ],
        "stations": {"80416": "Kraków Główny"},
    }
    stats_payload = _load_fixture(project_root, "operations_statistics.json")
    dv_payload = _load_fixture(project_root, "data_version_v1.json")

    sched_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/schedules").mock(
        return_value=httpx.Response(200, json=schedules_payload)
    )
    respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        return_value=httpx.Response(200, json=dv_payload)
    )
    ops_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/operations").mock(
        return_value=httpx.Response(200, json=ops_payload)
    )
    stats_route = respx.get("https://pdp-api.plk-sa.pl/api/v1/operations/statistics").mock(
        return_value=httpx.Response(200, json=stats_payload)
    )

    storage = SqliteStorage(settings.DATABASE_URL)
    storage.initialize()
    storage.sync_tracked_routes(settings.tracked_routes)
    cache = InMemoryTTLCache(default_ttl_seconds=60, utc_now_fn=lambda: now)
    budgeter = DualWindowBudgeter.from_settings(storage.connection, settings, now_fn=lambda: now)
    scheduler = AdaptiveScheduler.from_settings(settings)
    alerts = AlertEngine.from_settings(settings, storage=storage, now_fn=lambda: now)

    async with ResilientHttpClient(settings, budgeter, now_fn=lambda: now) as http_client:
        api = LivePlkApiClient(http_client, storage=storage, tracked_routes=settings.tracked_routes)
        poller = PollerService(
            settings, storage, cache, budgeter, scheduler, alerts, api, now_fn=lambda: now
        )

        # First sync fetches /schedules once; second sync is cached (0 calls)
        assert await poller.sync_schedule_metadata(now_utc=now) == 2
        assert await poller.sync_schedule_metadata(now_utc=now) == 0
        assert sched_route.call_count == 1

        res = await poller.poll_once(now_utc=now)
        assert res.outcome == "ok"
        assert res.snapshots_persisted == 2
        # No carriersInclude sent when carrier_code is omitted
        assert "carriersInclude" not in str(ops_route.calls[0].request.url)

        net = await poller.refresh_network_stats(now_utc=now)
        assert net is not None
        assert net.total_trains == 4200
        assert stats_route.call_count == 1

    snaps = storage.get_snapshots_for_date("2026-12-17")
    assert len(snaps) == 2
    by_order = {s.order_id: s for s in snaps}
    assert by_order["1001"].train_number == "REG 30512"
    assert by_order["1001"].train_name == "BIESZCZADY"
    assert by_order["1001"].carrier_code == "PR"
    assert by_order["1001"].effective_delay_minutes == 14
    assert by_order["1002"].train_number == "SKA3 33402"
    assert by_order["1002"].carrier_code == "KMŁ"

    persisted_net = storage.get_network_stats("2026-12-17")
    assert persisted_net is not None
    assert persisted_net.total_trains == 4200
    storage.close()


@respx.mock
async def test_incomplete_pagination_does_not_advance_cursor_and_prune_removes_old_rows(
    tmp_path: Path,
    project_root: Path,
) -> None:
    db_path = tmp_path / "pagination_prune.db"
    settings = _make_live_settings(tmp_path, project_root / "fixtures", db_path)
    storage = SqliteStorage(settings.DATABASE_URL)
    storage.initialize()
    storage.sync_tracked_routes(settings.tracked_routes)

    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    cache = InMemoryTTLCache(default_ttl_seconds=60, utc_now_fn=lambda: now)
    budgeter = DualWindowBudgeter.from_settings(storage.connection, settings, now_fn=lambda: now)
    scheduler = AdaptiveScheduler.from_settings(settings)
    alerts = AlertEngine.from_settings(settings, storage=storage, now_fn=lambda: now)

    # Burn 89 of 90 hourly slots so only 1 request remains (page 1 ok, page 2 hits quota)
    for _ in range(89):
        budgeter.acquire(RequestPurpose.VERSION_CHECK, now_utc=now)
    storage.set_poller_state("last_data_version", "dv-prev")

    page1_payload = {
        "generatedAt": "2026-12-17T10:00:00Z",
        "dataVersion": "dv-new-incomplete",
        "pagination": {"page": 1, "pageSize": 2500, "hasNextPage": True},
        "trains": [
            {
                "scheduleId": 1300,
                "orderId": 9001300,
                "operatingDate": "2026-12-17",
                "trainStatus": "P",
                "stations": [
                    {
                        "stationId": 33506,
                        "plannedArrival": "2026-12-17T10:15:00",
                        "arrivalDelayMinutes": 5,
                    }
                ],
            }
        ],
        "stations": {"33506": "Warszawa Zachodnia"},
    }
    respx.get("https://pdp-api.plk-sa.pl/api/v1/operations").mock(
        return_value=httpx.Response(200, json=page1_payload)
    )

    async with ResilientHttpClient(settings, budgeter, now_fn=lambda: now) as http:
        api = LivePlkApiClient(http, storage=storage, tracked_routes=settings.tracked_routes)
        poller = PollerService(
            settings, storage, cache, budgeter, scheduler, alerts, api, now_fn=lambda: now
        )
        res = await poller.poll_once(now_utc=now)
        assert res.outcome == "ok"
        assert res.snapshots_persisted == 1
        # Cursor MUST remain at dv-prev because page 2 was not fetched!
        assert storage.get_poller_state("last_data_version") == "dv-prev"

    # Insert an old snapshot (>30 days) and verify prune_old_records removes only old rows
    old_snap = storage.get_snapshots_for_date("2026-12-17")[0].model_copy(
        update={"operating_date": "2026-10-01", "data_version": "dv-ancient"}
    )
    storage.upsert_snapshot(old_snap)
    deleted = storage.prune_old_records(keep_days=30, now_utc=now)
    assert deleted["delay_snapshots"] == 1
    assert len(storage.get_snapshots_for_date("2026-10-01")) == 0
    assert len(storage.get_snapshots_for_date("2026-12-17")) == 1

    storage.close()
