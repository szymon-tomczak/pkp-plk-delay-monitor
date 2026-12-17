"""Dual-window quota budgeter backed by atomic SQLite WAL transactions."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from plk_monitor.config import Settings
from plk_monitor.models import QuotaStatus


class RequestPurpose(StrEnum):
    """Outbound HTTP request classification for quota accounting."""

    VERSION_CHECK = "version_check"
    DELTA_FETCH = "delta_fetch"
    BASELINE_FETCH = "baseline_fetch"
    STATISTICS = "statistics"
    RETRY = "retry"


class QuotaExhaustedError(Exception):
    """Raised before network I/O when hourly, daily, or retry-reserve quota is exhausted."""

    def __init__(self, window_type: str, message: str) -> None:
        super().__init__(message)
        self.window_type = window_type


def _ensure_utc(now_utc: datetime | None) -> datetime:
    if now_utc is None:
        return datetime.now(tz=UTC)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=UTC)
    return now_utc.astimezone(UTC)


def format_quota_window_keys(now_utc: datetime, quota_tz: ZoneInfo) -> tuple[str, str]:
    """Return offset-qualified (hour_window_key, day_window_key) in QUOTA_TIMEZONE."""
    utc_dt = _ensure_utc(now_utc)
    local_dt = utc_dt.astimezone(quota_tz)
    day_key = local_dt.strftime("%Y-%m-%d")

    offset = local_dt.utcoffset()
    if offset is None or offset == timedelta(0):
        hour_key = local_dt.strftime("%Y-%m-%dT%HZ")
    else:
        total_seconds = int(offset.total_seconds())
        sign = "+" if total_seconds >= 0 else "-"
        abs_seconds = abs(total_seconds)
        hours, rem = divmod(abs_seconds, 3600)
        minutes = rem // 60
        hour_key = f"{local_dt.strftime('%Y-%m-%dT%H')}{sign}{hours:02d}:{minutes:02d}"
    return hour_key, day_key


_UPSERT_QUOTA_SQL = """
INSERT INTO quota_ledger (
    window_type, window_key, requests_total,
    requests_version_check, requests_delta_fetch, requests_retry, requests_failed, updated_at
) VALUES (
    :window_type, :window_key, 1,
    :inc_version, :inc_delta, :inc_retry, 0, :now_utc
)
ON CONFLICT (window_type, window_key) DO UPDATE SET
    requests_total         = quota_ledger.requests_total + 1,
    requests_version_check = quota_ledger.requests_version_check + excluded.requests_version_check,
    requests_delta_fetch   = quota_ledger.requests_delta_fetch + excluded.requests_delta_fetch,
    requests_retry         = quota_ledger.requests_retry + excluded.requests_retry,
    updated_at             = excluded.updated_at
WHERE quota_ledger.requests_total < :effective_cap;
"""


class DualWindowBudgeter:
    """Enforces effective hourly and daily rate caps with reserved retry capacity."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        hourly_cap: int = 90,
        daily_cap: int = 900,
        retry_reserve_daily: int = 44,
        quota_timezone: str = "UTC",
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if hourly_cap < 1 or daily_cap < 1:
            raise ValueError("hourly_cap and daily_cap must be >= 1")
        if retry_reserve_daily < 0:
            raise ValueError("retry_reserve_daily must be >= 0")

        self._conn = conn
        self._hourly_cap = hourly_cap
        self._daily_cap = daily_cap
        self._retry_reserve_daily = retry_reserve_daily
        self._quota_tz = ZoneInfo(quota_timezone)
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))

    @classmethod
    def from_settings(
        cls,
        conn: sqlite3.Connection,
        settings: Settings,
        now_fn: Callable[[], datetime] | None = None,
    ) -> DualWindowBudgeter:
        """Create a DualWindowBudgeter configured from Settings."""
        return cls(
            conn,
            hourly_cap=settings.effective_hourly_cap,
            daily_cap=settings.effective_daily_cap,
            retry_reserve_daily=settings.RETRY_RESERVE_DAILY,
            quota_timezone=settings.QUOTA_TIMEZONE,
            now_fn=now_fn,
        )

    @property
    def hourly_cap(self) -> int:
        return self._hourly_cap

    @property
    def daily_cap(self) -> int:
        return self._daily_cap

    @property
    def retry_reserve_daily(self) -> int:
        return self._retry_reserve_daily

    @property
    def quota_timezone(self) -> ZoneInfo:
        return self._quota_tz

    def _current_utc(self, now_utc: datetime | None) -> datetime:
        return _ensure_utc(now_utc if now_utc is not None else self._now_fn())

    def _read_window_row(self, window_type: str, window_key: str) -> tuple[int, int, int]:
        """Return (requests_total, requests_delta_fetch, requests_retry) for a window."""
        row = self._conn.execute(
            """
            SELECT requests_total, requests_delta_fetch, requests_retry
            FROM quota_ledger
            WHERE window_type = ? AND window_key = ?;
            """,
            (window_type, window_key),
        ).fetchone()
        if row is None:
            return 0, 0, 0
        return (
            int(row["requests_total"]),
            int(row["requests_delta_fetch"]),
            int(row["requests_retry"]),
        )

    def get_status(self, *, now_utc: datetime | None = None) -> QuotaStatus:
        """Return current dual-window quota consumption snapshot without mutating state."""
        utc_dt = self._current_utc(now_utc)
        hour_key, day_key = format_quota_window_keys(utc_dt, self._quota_tz)
        hour_total, _, _ = self._read_window_row("hour", hour_key)
        day_total, day_deltas, day_retries = self._read_window_row("day", day_key)
        retry_reserve_remaining = max(0, self._retry_reserve_daily - day_retries)
        return QuotaStatus(
            hour_window_key=hour_key,
            day_window_key=day_key,
            hourly_used=hour_total,
            hourly_cap=self._hourly_cap,
            daily_used=day_total,
            daily_cap=self._daily_cap,
            retry_reserve_remaining=retry_reserve_remaining,
            delta_fetches_today=day_deltas,
        )

    def remaining_daily_poll_budget(self, *, now_utc: datetime | None = None) -> int:
        """Return remaining non-retry requests available in the current quota day."""
        status = self.get_status(now_utc=now_utc)
        non_retry_daily_cap = max(0, status.daily_cap - status.retry_reserve_remaining)
        return max(0, non_retry_daily_cap - status.daily_used)

    def remaining_immediate_poll_budget(self, *, now_utc: datetime | None = None) -> int:
        """Return remaining non-retry requests available right now across both windows."""
        status = self.get_status(now_utc=now_utc)
        hour_rem = max(0, status.hourly_cap - status.hourly_used)
        non_retry_daily_cap = max(0, status.daily_cap - status.retry_reserve_remaining)
        day_rem = max(0, non_retry_daily_cap - status.daily_used)
        return min(hour_rem, day_rem)

    def can_acquire(
        self,
        purpose: RequestPurpose,
        *,
        now_utc: datetime | None = None,
    ) -> bool:
        """Check whether a request with the given purpose can currently be acquired."""
        status = self.get_status(now_utc=now_utc)
        if status.hourly_used >= status.hourly_cap:
            return False
        if purpose == RequestPurpose.RETRY:
            return status.daily_used < status.daily_cap
        non_retry_daily_cap = max(0, status.daily_cap - status.retry_reserve_remaining)
        return status.daily_used < non_retry_daily_cap

    def acquire(
        self,
        purpose: RequestPurpose,
        *,
        now_utc: datetime | None = None,
    ) -> QuotaStatus:
        """Atomically reserve one outbound HTTP request slot before socket send."""
        utc_dt = self._current_utc(now_utc)
        now_iso = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        hour_key, day_key = format_quota_window_keys(utc_dt, self._quota_tz)

        inc_version = 1 if purpose == RequestPurpose.VERSION_CHECK else 0
        inc_delta = 1 if purpose == RequestPurpose.DELTA_FETCH else 0
        inc_retry = 1 if purpose == RequestPurpose.RETRY else 0

        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            hour_total, _, _ = self._read_window_row("hour", hour_key)
            day_total, day_deltas, day_retries = self._read_window_row("day", day_key)
            retry_reserve_remaining = max(0, self._retry_reserve_daily - day_retries)

            if hour_total >= self._hourly_cap:
                self._conn.execute("ROLLBACK;")
                raise QuotaExhaustedError(
                    "hour",
                    f"Hourly quota exhausted ({hour_total}/{self._hourly_cap}) for {hour_key}",
                )

            if purpose == RequestPurpose.RETRY:
                effective_day_cap = self._daily_cap
            else:
                effective_day_cap = max(0, self._daily_cap - retry_reserve_remaining)

            if day_total >= effective_day_cap:
                self._conn.execute("ROLLBACK;")
                if day_total >= self._daily_cap:
                    raise QuotaExhaustedError(
                        "day",
                        f"Daily quota exhausted ({day_total}/{self._daily_cap}) for {day_key}",
                    )
                raise QuotaExhaustedError(
                    "retry_reserve",
                    f"Daily non-retry quota exhausted ({day_total}/{effective_day_cap}); "
                    f"remaining {retry_reserve_remaining} slots reserved for retries",
                )

            cur_hour = self._conn.execute(
                _UPSERT_QUOTA_SQL,
                {
                    "window_type": "hour",
                    "window_key": hour_key,
                    "inc_version": inc_version,
                    "inc_delta": inc_delta,
                    "inc_retry": inc_retry,
                    "now_utc": now_iso,
                    "effective_cap": self._hourly_cap,
                },
            )
            if cur_hour.rowcount != 1:
                self._conn.execute("ROLLBACK;")
                raise QuotaExhaustedError(
                    "hour",
                    f"Hourly quota exhausted for {hour_key}",
                )

            cur_day = self._conn.execute(
                _UPSERT_QUOTA_SQL,
                {
                    "window_type": "day",
                    "window_key": day_key,
                    "inc_version": inc_version,
                    "inc_delta": inc_delta,
                    "inc_retry": inc_retry,
                    "now_utc": now_iso,
                    "effective_cap": effective_day_cap,
                },
            )
            if cur_day.rowcount != 1:
                self._conn.execute("ROLLBACK;")
                raise QuotaExhaustedError(
                    "day",
                    f"Daily quota exhausted for {day_key}",
                )

            self._conn.execute("COMMIT;")
        except QuotaExhaustedError:
            raise
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK;")
            raise

        new_day_retries = day_retries + inc_retry
        return QuotaStatus(
            hour_window_key=hour_key,
            day_window_key=day_key,
            hourly_used=hour_total + 1,
            hourly_cap=self._hourly_cap,
            daily_used=day_total + 1,
            daily_cap=self._daily_cap,
            retry_reserve_remaining=max(0, self._retry_reserve_daily - new_day_retries),
            delta_fetches_today=day_deltas + inc_delta,
        )

    def record_failure(self, *, now_utc: datetime | None = None) -> None:
        """Increment requests_failed for current hour and day ledger rows."""
        utc_dt = self._current_utc(now_utc)
        now_iso = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
        hour_key, day_key = format_quota_window_keys(utc_dt, self._quota_tz)

        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            for window_type, window_key in (("hour", hour_key), ("day", day_key)):
                self._conn.execute(
                    """
                    UPDATE quota_ledger
                    SET requests_failed = requests_failed + 1,
                        updated_at = ?
                    WHERE window_type = ? AND window_key = ?;
                    """,
                    (now_iso, window_type, window_key),
                )
            self._conn.execute("COMMIT;")
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK;")
            raise
