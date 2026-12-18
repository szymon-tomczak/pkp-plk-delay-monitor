"""Unit tests for FastAPI /health and /status endpoints, validation, and safe 500 handling."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from plk_monitor.cache import CachedSnapshot, InMemoryTTLCache
from plk_monitor.config import Settings, TrackedRouteConfig
from plk_monitor.models import TrainSnapshot, TrainStatus
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.scheduler import AdaptiveScheduler
from plk_monitor.storage import SqliteStorage
from plk_monitor.web import STATUS_CACHE_KEY, create_app


def _make_settings(tmp_path: Path, *, docs_enabled: bool = False) -> Settings:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  demo_mode: true\n", encoding="utf-8")
    return Settings(
        DEMO_MODE=True,
        CONFIG_FILE=cfg,
        FIXTURES_DIR=Path(__file__).resolve().parents[2] / "fixtures",
        PLK_API_KEY=SecretStr("super_secret_plk_key_123456"),
        ALERT_WEBHOOK_URL=SecretStr("https://hooks.example.com/secret/webhook_token"),
        API_DOCS_ENABLED=docs_enabled,
        CACHE_TTL_SECONDS=60,
        tracked_routes=[
            TrackedRouteConfig(
                route_id="WAW-KRK-IC1300",
                train_number="IC 1300",
                carrier_code="IC",
                station_id="33506",
                station_name="Warszawa Centralna -> Krakow Glowny",
            ),
            TrackedRouteConfig(
                route_id="GDN-WAW-EIP3500",
                train_number="EIP 3500",
                carrier_code="IC",
                station_id="13900",
                station_name="Gdansk Glowny -> Warszawa Centralna",
            ),
        ],
    )


def _sample_snapshots() -> list[TrainSnapshot]:
    return [
        TrainSnapshot(
            route_key="WAW-KRK-IC1300",
            train_number="IC 1300",
            station_id="33506",
            station_name="Warszawa Centralna -> Krakow Glowny",
            operating_date="2026-12-17",
            data_version="dv-101",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=22,
            departure_delay_minutes=22,
            effective_delay_minutes=22,
            recorded_at="2026-12-17T08:00:00Z",
        ),
        TrainSnapshot(
            route_key="GDN-WAW-EIP3500",
            train_number="EIP 3500",
            station_id="13900",
            station_name="Gdansk Glowny -> Warszawa Centralna",
            operating_date="2026-12-17",
            data_version="dv-101",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=1,
            departure_delay_minutes=1,
            effective_delay_minutes=1,
            recorded_at="2026-12-17T08:00:00Z",
        ),
    ]


def test_status_cold_start_503_then_fresh_then_stale_if_error_zero_secrets(
    tmp_path: Path,
    temp_db: SqliteStorage,
) -> None:
    settings = _make_settings(tmp_path)
    temp_db.sync_tracked_routes(settings.tracked_routes)
    temp_db.set_poller_state("polling_mode", "two_call")
    temp_db.set_poller_state("last_data_version", "dv-101")

    mono = [100.0]
    utc_now = [datetime(2026, 12, 17, 8, 0, 0, tzinfo=UTC)]
    cache = InMemoryTTLCache(
        default_ttl_seconds=60,
        monotonic_fn=lambda: mono[0],
        utc_now_fn=lambda: utc_now[0],
    )
    budgeter = DualWindowBudgeter.from_settings(
        temp_db.connection, settings, now_fn=lambda: utc_now[0]
    )
    budgeter.acquire(RequestPurpose.VERSION_CHECK, now_utc=utc_now[0])
    budgeter.acquire(RequestPurpose.DELTA_FETCH, now_utc=utc_now[0])
    scheduler = AdaptiveScheduler.from_settings(settings)

    app = create_app(
        settings,
        temp_db,
        cache,
        budgeter=budgeter,
        scheduler=scheduler,
        now_fn=lambda: utc_now[0],
    )
    client = TestClient(app)

    # 1. Cold start -> 503
    cold_resp = client.get("/status")
    assert cold_resp.status_code == 503
    assert cold_resp.json()["data_status"] == "unavailable"

    # Health on empty cache -> 200 degraded
    health_cold = client.get("/health")
    assert health_cold.status_code == 200
    assert health_cold.json()["status"] == "degraded"
    assert health_cold.json()["db"] == "ok"

    # 2. Populate cache -> 200 fresh
    cache.set(STATUS_CACHE_KEY, _sample_snapshots(), data_version="dv-101")
    fresh_resp = client.get("/status")
    assert fresh_resp.status_code == 200
    body = fresh_resp.json()
    assert body["data_status"] == "fresh"
    assert body["stale"] is False
    assert body["last_updated"] == "2026-12-17T08:00:00Z"
    assert body["data_version"] == "dv-101"
    assert body["total_routes"] == 2
    assert len(body["routes"]) == 2
    assert body["quota"]["hourly_used"] == 2
    assert body["quota"]["hourly_cap"] == 90
    assert body["quota"]["daily_used"] == 2
    assert body["quota"]["daily_cap"] == 900
    assert body["poller"]["polling_mode"] == "two_call"
    assert body["poller"]["last_data_version"] == "dv-101"
    assert body["poller"]["next_interval_seconds"] == 90

    # Ensure zero secrets leak into /status
    serialized = fresh_resp.text
    assert "super_secret_plk_key_123456" not in serialized
    assert "webhook_token" not in serialized

    # Verify HTTP security headers
    assert fresh_resp.headers["x-content-type-options"] == "nosniff"
    assert fresh_resp.headers["x-frame-options"] == "DENY"
    assert fresh_resp.headers["referrer-policy"] == "no-referrer"
    assert fresh_resp.headers["cache-control"] == "no-store"

    # Health when fresh -> ok
    health_ok = client.get("/health")
    assert health_ok.status_code == 200
    assert health_ok.json()["status"] == "ok"

    # 3. Advance monotonic clock past TTL -> stale-if-error preserves original last_updated
    mono[0] = 165.0
    utc_now[0] += timedelta(seconds=65)
    stale_resp = client.get("/status")
    assert stale_resp.status_code == 200
    stale_body = stale_resp.json()
    assert stale_body["data_status"] == "stale-if-error"
    assert stale_body["stale"] is True
    assert stale_body["last_updated"] == "2026-12-17T08:00:00Z"


def test_status_query_validation_filtering_and_pagination(
    tmp_path: Path,
    temp_db: SqliteStorage,
) -> None:
    settings = _make_settings(tmp_path)
    cache = InMemoryTTLCache(default_ttl_seconds=60)
    cache.set(STATUS_CACHE_KEY, _sample_snapshots(), data_version="dv-101")
    client = TestClient(create_app(settings, temp_db, cache))

    # Trailing newline and invalid chars -> 422
    for bad_route_id in ("WAW-KRK-IC1300\n", "", "a" * 33, "bad/id", "WAW;DROP"):
        resp = client.get("/status", params={"route_id": bad_route_id})
        assert resp.status_code == 422, f"Expected 422 for route_id={bad_route_id!r}"

    # Bounds on limit and offset -> 422
    assert client.get("/status", params={"limit": 0}).status_code == 422
    assert client.get("/status", params={"limit": 201}).status_code == 422
    assert client.get("/status", params={"offset": -1}).status_code == 422
    assert client.get("/status", params={"offset": 10001}).status_code == 422

    # Valid unknown route_id -> 200 with empty routes
    unknown_resp = client.get("/status", params={"route_id": "UNKNOWN-ROUTE-999"})
    assert unknown_resp.status_code == 200
    assert unknown_resp.json()["routes"] == []
    assert unknown_resp.json()["total_routes"] == 0

    # Valid matching route_id -> 200 with 1 route
    matched = client.get("/status", params={"route_id": "WAW-KRK-IC1300"})
    assert matched.status_code == 200
    assert matched.json()["total_routes"] == 1
    assert matched.json()["routes"][0]["route_key"] == "WAW-KRK-IC1300"

    # Pagination
    paged = client.get("/status", params={"limit": 1, "offset": 1})
    assert paged.status_code == 200
    assert paged.json()["total_routes"] == 2
    assert len(paged.json()["routes"]) == 1
    assert paged.json()["routes"][0]["route_key"] == "GDN-WAW-EIP3500"


def test_health_returns_503_when_db_fails(
    tmp_path: Path,
    temp_db: SqliteStorage,
) -> None:
    settings = _make_settings(tmp_path)
    cache = InMemoryTTLCache(default_ttl_seconds=60)
    app = create_app(settings, temp_db, cache)
    client = TestClient(app)

    # Close DB so SELECT 1 fails
    temp_db.close()
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unhealthy", "db": "error"}


def test_docs_disabled_by_default_and_safe_500_handler(
    tmp_path: Path,
    temp_db: SqliteStorage,
) -> None:
    settings_no_docs = _make_settings(tmp_path, docs_enabled=False)

    class _ExplodingCache:
        def get_with_stale(self, key: str) -> tuple[CachedSnapshot | None, bool]:
            raise RuntimeError("sqlite error at C:\\secret\\path\\monitor.db password=leak")

        def set(self, *args: Any, **kwargs: Any) -> CachedSnapshot:
            raise NotImplementedError

        def delete(self, key: str) -> None:
            raise NotImplementedError

    app = create_app(settings_no_docs, temp_db, _ExplodingCache())
    client = TestClient(app, raise_server_exceptions=False)

    assert client.get("/docs").status_code == 404
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 404

    resp_500 = client.get("/status")
    assert resp_500.status_code == 500
    payload = resp_500.json()
    assert set(payload.keys()) == {"error", "request_id"}
    assert payload["error"] == "internal_server_error"
    UUID(payload["request_id"])  # valid UUIDv4
    assert "sqlite" not in resp_500.text.lower()
    assert "password" not in resp_500.text.lower()
    assert "monitor.db" not in resp_500.text.lower()


@pytest.mark.parametrize("docs_enabled", [True, False])
def test_docs_toggle(tmp_path: Path, temp_db: SqliteStorage, docs_enabled: bool) -> None:
    settings = _make_settings(tmp_path, docs_enabled=docs_enabled)
    cache = InMemoryTTLCache(default_ttl_seconds=60)
    client = TestClient(create_app(settings, temp_db, cache))
    expected = 200 if docs_enabled else 404
    assert client.get("/openapi.json").status_code == expected
