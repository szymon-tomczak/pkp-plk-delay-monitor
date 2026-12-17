"""Adaptive peak/idle scheduler with rolling churn switch and dynamic pacing guard."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from plk_monitor.config import Settings
from plk_monitor.models import QuotaStatus


class PollingMode(StrEnum):
    """Poller fetch strategy selected per tick."""

    TWO_CALL = "two_call"
    SINGLE_CALL = "single_call"


@dataclass(frozen=True, slots=True)
class ScheduleDecision:
    """Computed polling mode and sleep interval for the next scheduler tick."""

    mode: PollingMode
    interval_seconds: int
    base_interval_seconds: int
    is_peak: bool
    pacing_guard_active: bool
    rolling_churn_rate: float
    delta_fetches_remaining: int
    remaining_scheduled_ticks: int
    available_daily_poll_budget: int
    remaining_seconds_in_quota_day: int


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(tz=UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class AdaptiveScheduler:
    """Schedules 16h peak (90s) / 8h idle (300s) polling with quota-aware adaptation."""

    def __init__(
        self,
        *,
        timezone: str = "Europe/Warsaw",
        quota_timezone: str = "UTC",
        peak_start_hour: int = 6,
        peak_end_hour: int = 22,
        peak_interval_seconds: int = 90,
        idle_interval_seconds: int = 300,
        churn_switch_threshold: float = 0.50,
        delta_budget_daily: int = 119,
        delta_reserve_floor: int = 15,
        churn_window_seconds: int = 3600,
    ) -> None:
        if peak_start_hour == peak_end_hour:
            raise ValueError("peak_start_hour and peak_end_hour must differ")
        self._app_tz = ZoneInfo(timezone)
        self._quota_tz = ZoneInfo(quota_timezone)
        self._peak_start_hour = peak_start_hour
        self._peak_end_hour = peak_end_hour
        self._peak_interval_seconds = peak_interval_seconds
        self._idle_interval_seconds = idle_interval_seconds
        self._churn_switch_threshold = churn_switch_threshold
        self._delta_budget_daily = delta_budget_daily
        self._delta_reserve_floor = delta_reserve_floor
        self._churn_window_seconds = churn_window_seconds
        self._version_checks: deque[tuple[datetime, bool]] = deque()

    @classmethod
    def from_settings(cls, settings: Settings) -> AdaptiveScheduler:
        """Build an AdaptiveScheduler from validated Settings."""
        scheduler = cls(
            timezone=settings.TIMEZONE,
            quota_timezone=settings.QUOTA_TIMEZONE,
            peak_start_hour=settings.PEAK_WINDOW_START_HOUR,
            peak_end_hour=settings.PEAK_WINDOW_END_HOUR,
            peak_interval_seconds=settings.POLL_INTERVAL_PEAK_SECONDS,
            idle_interval_seconds=settings.POLL_INTERVAL_IDLE_SECONDS,
            churn_switch_threshold=settings.CHURN_SWITCH_THRESHOLD,
            delta_budget_daily=0,
            delta_reserve_floor=settings.DELTA_RESERVE_FLOOR,
        )
        # Daily delta budget = daily cap minus base ticks, 1 stats call, and retry reserve.
        ref_start = datetime(2026, 1, 15, 0, 0, tzinfo=scheduler._quota_tz).astimezone(UTC)
        base_ticks = scheduler.count_remaining_scheduled_ticks(ref_start)
        delta_budget = max(
            0,
            settings.effective_daily_cap - base_ticks - 1 - settings.RETRY_RESERVE_DAILY,
        )
        scheduler._delta_budget_daily = delta_budget
        return scheduler

    def is_peak_hour(self, local_hour: int) -> bool:
        """Return True if local_hour falls inside the configured peak window."""
        if self._peak_start_hour < self._peak_end_hour:
            return self._peak_start_hour <= local_hour < self._peak_end_hour
        return local_hour >= self._peak_start_hour or local_hour < self._peak_end_hour

    def base_interval_for(self, now_utc: datetime) -> tuple[int, bool]:
        """Return (base_interval_seconds, is_peak) for a UTC instant in TIMEZONE."""
        local_dt = _ensure_utc(now_utc).astimezone(self._app_tz)
        peak = self.is_peak_hour(local_dt.hour)
        return (
            self._peak_interval_seconds if peak else self._idle_interval_seconds,
            peak,
        )

    def next_quota_midnight_utc(self, now_utc: datetime) -> datetime:
        """Compute the next 00:00 reset instant in QUOTA_TIMEZONE, converted to UTC."""
        utc_dt = _ensure_utc(now_utc)
        quota_local = utc_dt.astimezone(self._quota_tz)
        next_day = quota_local.date() + timedelta(days=1)
        next_midnight_local = datetime(
            next_day.year,
            next_day.month,
            next_day.day,
            0,
            0,
            0,
            tzinfo=self._quota_tz,
        )
        return next_midnight_local.astimezone(UTC)

    def count_remaining_scheduled_ticks(
        self,
        now_utc: datetime,
        until_utc: datetime | None = None,
    ) -> int:
        """Count remaining base-cadence ticks from now_utc until quota reset boundary."""
        cursor = _ensure_utc(now_utc)
        end_utc = (
            _ensure_utc(until_utc)
            if until_utc is not None
            else self.next_quota_midnight_utc(cursor)
        )
        ticks = 0
        while cursor < end_utc:
            interval, _ = self.base_interval_for(cursor)
            ticks += 1
            cursor += timedelta(seconds=interval)
        return ticks

    def _prune_version_checks(self, now_utc: datetime) -> None:
        cutoff = now_utc - timedelta(seconds=self._churn_window_seconds)
        while self._version_checks and self._version_checks[0][0] < cutoff:
            self._version_checks.popleft()

    def record_version_check(
        self,
        changed: bool,
        *,
        now_utc: datetime | None = None,
    ) -> None:
        """Record whether a /data-version poll observed a new version."""
        utc_dt = _ensure_utc(now_utc)
        self._prune_version_checks(utc_dt)
        self._version_checks.append((utc_dt, changed))

    def rolling_churn_rate(self, *, now_utc: datetime | None = None) -> float:
        """Return fraction of version checks in the rolling 1h window that changed."""
        utc_dt = _ensure_utc(now_utc)
        self._prune_version_checks(utc_dt)
        if not self._version_checks:
            return 0.0
        changed_count = sum(1 for _, changed in self._version_checks if changed)
        return changed_count / len(self._version_checks)

    def evaluate(
        self,
        quota_status: QuotaStatus,
        *,
        now_utc: datetime | None = None,
    ) -> ScheduleDecision:
        """Compute polling mode (Two-Call vs Single-Call) and adaptive interval."""
        utc_dt = _ensure_utc(now_utc)
        base_interval, is_peak = self.base_interval_for(utc_dt)
        reset_utc = self.next_quota_midnight_utc(utc_dt)
        remaining_seconds = max(1, math.ceil((reset_utc - utc_dt).total_seconds()))
        remaining_ticks = self.count_remaining_scheduled_ticks(utc_dt, until_utc=reset_utc)

        non_retry_daily_cap = max(0, quota_status.daily_cap - quota_status.retry_reserve_remaining)
        avail_daily = max(0, non_retry_daily_cap - quota_status.daily_used)
        avail_hourly = max(0, quota_status.hourly_cap - quota_status.hourly_used)
        avail_immediate = min(avail_hourly, avail_daily)

        delta_remaining = max(0, self._delta_budget_daily - quota_status.delta_fetches_today)
        churn_rate = self.rolling_churn_rate(now_utc=utc_dt)

        pacing_guard_active = avail_daily < remaining_ticks
        if pacing_guard_active:
            paced = max(
                base_interval,
                math.ceil(remaining_seconds / max(1, avail_daily)),
            )
            effective_interval = min(paced, remaining_seconds, 3600)
        else:
            effective_interval = min(base_interval, remaining_seconds)

        use_single_call = (
            churn_rate > self._churn_switch_threshold
            or delta_remaining <= self._delta_reserve_floor
            or pacing_guard_active
            or avail_immediate <= 2
        )
        mode = PollingMode.SINGLE_CALL if use_single_call else PollingMode.TWO_CALL

        return ScheduleDecision(
            mode=mode,
            interval_seconds=effective_interval,
            base_interval_seconds=base_interval,
            is_peak=is_peak,
            pacing_guard_active=pacing_guard_active,
            rolling_churn_rate=churn_rate,
            delta_fetches_remaining=delta_remaining,
            remaining_scheduled_ticks=remaining_ticks,
            available_daily_poll_budget=avail_daily,
            remaining_seconds_in_quota_day=remaining_seconds,
        )
