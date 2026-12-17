"""Unit tests for DualWindowBudgeter (90/h, 900/day, 44 retry reserve, persistence)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from plk_monitor.quota import (
    DualWindowBudgeter,
    QuotaExhaustedError,
    RequestPurpose,
    format_quota_window_keys,
)
from plk_monitor.storage import SqliteStorage


def test_hourly_cap_enforced_at_90(temp_db: SqliteStorage) -> None:
    now = datetime(2026, 12, 17, 14, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter(
        temp_db.connection,
        hourly_cap=90,
        daily_cap=900,
        retry_reserve_daily=44,
        now_fn=lambda: now,
    )

    for i in range(90):
        status = budgeter.acquire(RequestPurpose.VERSION_CHECK)
        assert status.hourly_used == i + 1
        assert status.daily_used == i + 1

    with pytest.raises(QuotaExhaustedError) as exc_info:
        budgeter.acquire(RequestPurpose.VERSION_CHECK)
    assert exc_info.value.window_type == "hour"
    assert budgeter.get_status().hourly_used == 90


def test_daily_cap_and_44_retry_reserve_isolation(temp_db: SqliteStorage) -> None:
    start = datetime(2026, 12, 17, 0, 5, 0, tzinfo=UTC)
    current = [start]
    budgeter = DualWindowBudgeter(
        temp_db.connection,
        hourly_cap=90,
        daily_cap=900,
        retry_reserve_daily=44,
        now_fn=lambda: current[0],
    )

    # Spread 856 non-retry requests across hours (<= 90/h)
    for i in range(856):
        hour_offset = i // 80
        current[0] = start + timedelta(hours=hour_offset)
        purpose = RequestPurpose.DELTA_FETCH if i % 7 == 0 else RequestPurpose.VERSION_CHECK
        status = budgeter.acquire(purpose)
        assert status.daily_used == i + 1

    # 857th non-retry call must be blocked because 44 slots are reserved for retries
    current[0] = start + timedelta(hours=15)
    with pytest.raises(QuotaExhaustedError) as exc_info:
        budgeter.acquire(RequestPurpose.VERSION_CHECK)
    assert exc_info.value.window_type == "retry_reserve"
    assert budgeter.remaining_daily_poll_budget() == 0

    # Reserved 44 retry slots remain usable up to 900/day
    for r in range(44):
        status = budgeter.acquire(RequestPurpose.RETRY)
        assert status.daily_used == 856 + r + 1
        assert status.retry_reserve_remaining == 44 - (r + 1)

    with pytest.raises(QuotaExhaustedError) as exc_info_day:
        budgeter.acquire(RequestPurpose.RETRY)
    assert exc_info_day.value.window_type == "day"
    assert budgeter.get_status().daily_used == 900


def test_early_retries_reduce_remaining_reserve_preserving_non_retry_cap(
    temp_db: SqliteStorage,
) -> None:
    start = datetime(2026, 12, 17, 1, 0, 0, tzinfo=UTC)
    current = [start]
    budgeter = DualWindowBudgeter(
        temp_db.connection,
        hourly_cap=90,
        daily_cap=900,
        retry_reserve_daily=44,
        now_fn=lambda: current[0],
    )

    # Consume 5 retries early -> 39 retry reserve remaining
    for _ in range(5):
        budgeter.acquire(RequestPurpose.RETRY)
    assert budgeter.get_status().retry_reserve_remaining == 39

    # Non-retry calls can still use all 856 (= 900 - 44) slots
    for i in range(856):
        current[0] = start + timedelta(hours=1 + (i // 80))
        budgeter.acquire(RequestPurpose.VERSION_CHECK)

    # Next non-retry blocked at 861 total (leaving 39 for retries)
    current[0] = start + timedelta(hours=15)
    with pytest.raises(QuotaExhaustedError) as exc_info:
        budgeter.acquire(RequestPurpose.BASELINE_FETCH)
    assert exc_info.value.window_type == "retry_reserve"

    # Remaining 39 retries succeed to 900
    for _ in range(39):
        budgeter.acquire(RequestPurpose.RETRY)
    assert budgeter.get_status().daily_used == 900


def test_quota_ledger_persists_across_restarts_and_records_failures(tmp_path: Path) -> None:
    db_url = f"sqlite:///{(tmp_path / 'persist.db').as_posix()}"
    now = datetime(2026, 12, 17, 10, 30, 0, tzinfo=UTC)

    storage1 = SqliteStorage(db_url)
    storage1.initialize()
    b1 = DualWindowBudgeter(storage1.connection, now_fn=lambda: now)
    b1.acquire(RequestPurpose.VERSION_CHECK)
    b1.acquire(RequestPurpose.DELTA_FETCH)
    b1.record_failure()
    storage1.close()

    storage2 = SqliteStorage(db_url)
    storage2.initialize()
    try:
        b2 = DualWindowBudgeter(storage2.connection, now_fn=lambda: now)
        status = b2.get_status()
        assert status.hourly_used == 2
        assert status.daily_used == 2
        assert status.delta_fetches_today == 1

        row = storage2.connection.execute(
            "SELECT requests_failed, requests_version_check, requests_delta_fetch "
            "FROM quota_ledger WHERE window_type = 'day';"
        ).fetchone()
        assert row is not None
        assert int(row["requests_failed"]) == 1
        assert int(row["requests_version_check"]) == 1
        assert int(row["requests_delta_fetch"]) == 1
    finally:
        storage2.close()


def test_offset_qualified_hour_keys_handle_dst_fallback() -> None:
    from zoneinfo import ZoneInfo

    warsaw = ZoneInfo("Europe/Warsaw")
    # 2026-10-25 fall-back: 00:30 UTC is 02:30+02:00, 01:30 UTC is 02:30+01:00
    h1, d1 = format_quota_window_keys(datetime(2026, 10, 25, 0, 30, tzinfo=UTC), warsaw)
    h2, d2 = format_quota_window_keys(datetime(2026, 10, 25, 1, 30, tzinfo=UTC), warsaw)
    assert h1 == "2026-10-25T02+02:00"
    assert h2 == "2026-10-25T02+01:00"
    assert h1 != h2
    assert d1 == d2 == "2026-10-25"

    utc_h, utc_d = format_quota_window_keys(
        datetime(2026, 12, 17, 14, 0, tzinfo=UTC), ZoneInfo("UTC")
    )
    assert utc_h == "2026-12-17T14Z"
    assert utc_d == "2026-12-17"
