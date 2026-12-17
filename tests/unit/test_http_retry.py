"""Unit tests for ResilientHttpClient retries, Retry-After clamping, 410 resync, and TLS."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr

from plk_monitor.api_contract import LivePlkApiClient
from plk_monitor.config import Settings
from plk_monitor.http_client import (
    CursorExpiredError,
    PlkAuthError,
    PlkUpstreamError,
    ResilientHttpClient,
    compute_full_jitter_backoff,
    parse_retry_after,
)
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.storage import SqliteStorage


def _make_settings() -> Settings:
    return Settings(
        DEMO_MODE=False,
        PLK_API_KEY=SecretStr("valid_test_api_key_123456"),
        MAX_RETRIES=2,
        RETRY_BACKOFF_BASE_SECONDS=2.0,
        RETRY_BACKOFF_CAP_SECONDS=60.0,
        RETRY_AFTER_MAX_SECONDS=900,
    )


def test_parse_retry_after_integer_http_date_and_malformed() -> None:
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)

    assert parse_retry_after("5", now_utc=now) == 5
    assert parse_retry_after("0", now_utc=now) == 1
    assert parse_retry_after("5000", now_utc=now, max_seconds=900) == 900
    assert parse_retry_after("Thu, 17 Dec 2026 12:02:00 GMT", now_utc=now) == 120
    # Naive HTTP-date normalized to UTC
    assert parse_retry_after("Thu, 17 Dec 2026 12:01:00", now_utc=now) == 60

    for bad in (None, "", "  ", "-5", "1.5", "NaN", "inf", "not-a-date"):
        assert parse_retry_after(bad, now_utc=now) is None


def test_full_jitter_backoff_within_bounds() -> None:
    for attempt in range(4):
        val = compute_full_jitter_backoff(attempt, base_seconds=2.0, cap_seconds=60.0)
        assert 0.0 <= val <= min(60.0, 2.0 * (2**attempt))


@respx.mock
async def test_5xx_retries_max_2_and_bills_every_attempt(
    temp_db: SqliteStorage,
    project_root: Path,
) -> None:
    settings = _make_settings()
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter.from_settings(temp_db.connection, settings, now_fn=lambda: now)
    err_503 = json.loads((project_root / "fixtures" / "error_503.json").read_text(encoding="utf-8"))

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        return_value=httpx.Response(503, json=err_503)
    )

    async with ResilientHttpClient(
        settings,
        budgeter,
        sleep_fn=fake_sleep,
        now_fn=lambda: now,
        uniform_fn=lambda lo, hi: hi,
    ) as client:
        with pytest.raises(PlkUpstreamError):
            await client.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)

    assert route.call_count == 3  # 1 initial + 2 retries
    assert sleeps == [2.0, 4.0]
    status = budgeter.get_status()
    assert status.daily_used == 3
    assert status.retry_reserve_remaining == 42
    row = temp_db.connection.execute(
        "SELECT requests_version_check, requests_retry, requests_failed "
        "FROM quota_ledger WHERE window_type = 'day';"
    ).fetchone()
    assert row is not None
    assert int(row["requests_version_check"]) == 1
    assert int(row["requests_retry"]) == 2
    assert int(row["requests_failed"]) == 3


@respx.mock
async def test_429_retry_after_clamped_and_poll_window_abort(
    temp_db: SqliteStorage,
    project_root: Path,
) -> None:
    settings = _make_settings()
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter.from_settings(temp_db.connection, settings, now_fn=lambda: now)
    err_429 = json.loads((project_root / "fixtures" / "error_429.json").read_text(encoding="utf-8"))
    ok_dv = json.loads(
        (project_root / "fixtures" / "data_version_v1.json").read_text(encoding="utf-8")
    )

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    # First 429 asks for 2000s (clamped to 900s), second succeeds
    route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        side_effect=[
            httpx.Response(429, json=err_429, headers={"Retry-After": "2000"}),
            httpx.Response(200, json=ok_dv),
        ]
    )

    async with ResilientHttpClient(
        settings,
        budgeter,
        sleep_fn=fake_sleep,
        now_fn=lambda: now,
    ) as client:
        resp = await client.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)
        assert resp.status_code == 200

    assert route.call_count == 2
    assert sleeps == [900.0]

    # When remaining poll window is only 60s and Retry-After is 120s, abort immediately
    sleeps.clear()
    respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        return_value=httpx.Response(429, json=err_429, headers={"Retry-After": "120"})
    )
    async with ResilientHttpClient(
        settings,
        budgeter,
        sleep_fn=fake_sleep,
        now_fn=lambda: now,
        remaining_poll_window_fn=lambda: 60.0,
    ) as client:
        with pytest.raises(PlkUpstreamError):
            await client.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)
    assert sleeps == []


@respx.mock
async def test_401_fails_fast_without_retries_and_sends_api_key_header(
    temp_db: SqliteStorage,
) -> None:
    settings = _make_settings()
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter.from_settings(temp_db.connection, settings, now_fn=lambda: now)

    route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        return_value=httpx.Response(401, json={"error": "Unauthorized"})
    )

    async with ResilientHttpClient(settings, budgeter, now_fn=lambda: now) as client:
        with pytest.raises(PlkAuthError):
            await client.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)

    assert route.call_count == 1
    assert route.calls[0].request.headers["X-API-Key"] == "valid_test_api_key_123456"
    assert budgeter.get_status().daily_used == 1


@respx.mock
async def test_timeout_retries_then_recovers(temp_db: SqliteStorage) -> None:
    settings = _make_settings()
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter.from_settings(temp_db.connection, settings, now_fn=lambda: now)
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    route = respx.get("https://pdp-api.plk-sa.pl/api/v1/data-version").mock(
        side_effect=[
            httpx.ReadTimeout("timed out"),
            httpx.Response(200, json={"dataVersion": "v-ok"}),
        ]
    )

    async with ResilientHttpClient(
        settings,
        budgeter,
        sleep_fn=fake_sleep,
        now_fn=lambda: now,
        uniform_fn=lambda lo, hi: 1.0,
    ) as client:
        resp = await client.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)
        assert resp.json()["dataVersion"] == "v-ok"

    assert route.call_count == 2
    assert sleeps == [1.0]


@respx.mock
async def test_410_gone_clears_cursor_and_resyncs_baseline(
    temp_db: SqliteStorage,
    project_root: Path,
) -> None:
    settings = _make_settings()
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter.from_settings(temp_db.connection, settings, now_fn=lambda: now)
    temp_db.set_poller_state("last_data_version", "old-expired-cursor")

    err_410 = json.loads((project_root / "fixtures" / "error_410.json").read_text(encoding="utf-8"))
    ops_ok = json.loads(
        (project_root / "fixtures" / "operations_normal.json").read_text(encoding="utf-8")
    )

    route = respx.get("https://pdp-api.plk-sa.pl/api/v1/operations").mock(
        side_effect=[
            httpx.Response(410, json=err_410),
            httpx.Response(200, json=ops_ok),
        ]
    )

    async with ResilientHttpClient(settings, budgeter, now_fn=lambda: now) as http:
        # Direct HTTP call raises CursorExpiredError
        with pytest.raises(CursorExpiredError):
            await http.get(
                "/operations",
                purpose=RequestPurpose.DELTA_FETCH,
                params={"since": "old-expired-cursor"},
            )

    # Reset mock for LivePlkApiClient full 410 -> baseline recovery flow
    route.reset()
    route.side_effect = [
        httpx.Response(410, json=err_410),
        httpx.Response(200, json=ops_ok),
    ]
    async with ResilientHttpClient(settings, budgeter, now_fn=lambda: now) as http:
        api = LivePlkApiClient(http, storage=temp_db)
        page = await api.fetch_operations(stations=["33506"], since="old-expired-cursor")

    assert temp_db.get_poller_state("last_data_version") is None
    assert "since" in str(route.calls[0].request.url)
    assert "since" not in str(route.calls[1].request.url)
    assert page.data_version == "11111111-1111-4111-8111-111111111101"
    assert len(page.operations) == 1
