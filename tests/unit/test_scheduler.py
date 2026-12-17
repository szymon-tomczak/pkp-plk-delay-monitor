"""Unit tests for AdaptiveScheduler (90s/300s cadence, DST, 736 ticks, churn, pacing)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from plk_monitor.models import QuotaStatus
from plk_monitor.scheduler import AdaptiveScheduler, PollingMode


def _make_status(
    *,
    hourly_used: int = 0,
    hourly_cap: int = 90,
    daily_used: int = 0,
    daily_cap: int = 900,
    retry_reserve_remaining: int = 44,
    delta_fetches_today: int = 0,
) -> QuotaStatus:
    return QuotaStatus(
        hour_window_key="2026-12-17T10Z",
        day_window_key="2026-12-17",
        hourly_used=hourly_used,
        hourly_cap=hourly_cap,
        daily_used=daily_used,
        daily_cap=daily_cap,
        retry_reserve_remaining=retry_reserve_remaining,
        delta_fetches_today=delta_fetches_today,
    )


def test_peak_and_idle_intervals_winter_and_summer() -> None:
    scheduler = AdaptiveScheduler()

    # Winter (CET +01:00): 05:30 UTC == 06:30 CET (Peak); 21:00 UTC == 22:00 CET (Idle)
    interval_peak, is_peak = scheduler.base_interval_for(datetime(2026, 12, 17, 5, 30, tzinfo=UTC))
    assert is_peak is True
    assert interval_peak == 90

    interval_idle, is_peak_idle = scheduler.base_interval_for(
        datetime(2026, 12, 17, 21, 0, tzinfo=UTC)
    )
    assert is_peak_idle is False
    assert interval_idle == 300

    # Summer (CEST +02:00): 04:00 UTC == 06:00 CEST (Peak); 20:00 UTC == 22:00 CEST (Idle)
    interval_sum_peak, sum_peak = scheduler.base_interval_for(
        datetime(2026, 7, 15, 4, 0, tzinfo=UTC)
    )
    assert sum_peak is True
    assert interval_sum_peak == 90

    interval_sum_idle, sum_idle = scheduler.base_interval_for(
        datetime(2026, 7, 15, 20, 0, tzinfo=UTC)
    )
    assert sum_idle is False
    assert interval_sum_idle == 300


def test_736_base_ticks_on_normal_and_dst_transition_days() -> None:
    scheduler = AdaptiveScheduler()

    normal_day = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
    spring_dst = datetime(2026, 3, 29, 0, 0, tzinfo=UTC)
    fall_dst = datetime(2026, 10, 25, 0, 0, tzinfo=UTC)

    assert scheduler.count_remaining_scheduled_ticks(normal_day) == 736
    assert scheduler.count_remaining_scheduled_ticks(spring_dst) == 736
    assert scheduler.count_remaining_scheduled_ticks(fall_dst) == 736


def test_two_call_to_single_call_churn_and_budget_triggers() -> None:
    scheduler = AdaptiveScheduler()
    now = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)

    # Healthy baseline -> TWO_CALL
    decision = scheduler.evaluate(_make_status(), now_utc=now)
    assert decision.mode == PollingMode.TWO_CALL
    assert decision.interval_seconds == 90
    assert decision.pacing_guard_active is False

    # Rolling 1h churn > 50% (3/4 = 0.75) -> SINGLE_CALL
    scheduler.record_version_check(True, now_utc=now - timedelta(minutes=20))
    scheduler.record_version_check(True, now_utc=now - timedelta(minutes=15))
    scheduler.record_version_check(True, now_utc=now - timedelta(minutes=10))
    scheduler.record_version_check(False, now_utc=now - timedelta(minutes=5))
    decision_churn = scheduler.evaluate(_make_status(), now_utc=now)
    assert decision_churn.rolling_churn_rate == 0.75
    assert decision_churn.mode == PollingMode.SINGLE_CALL

    # Once older high-churn samples age out (> 1h), churn drops <= 0.50 and returns to TWO_CALL
    later = now + timedelta(minutes=50)
    scheduler.record_version_check(False, now_utc=later)
    decision_recovered = scheduler.evaluate(_make_status(), now_utc=later)
    assert decision_recovered.rolling_churn_rate == 1 / 3
    assert decision_recovered.mode == PollingMode.TWO_CALL

    even_later = now + timedelta(minutes=56)
    scheduler.record_version_check(False, now_utc=even_later)
    assert scheduler.rolling_churn_rate(now_utc=even_later) == 0.0

    # delta_fetches_remaining <= 15 (119 - 104 = 15) -> SINGLE_CALL
    decision_delta = scheduler.evaluate(_make_status(delta_fetches_today=104), now_utc=now)
    assert decision_delta.delta_fetches_remaining == 15
    assert decision_delta.mode == PollingMode.SINGLE_CALL

    # Immediate hourly poll budget <= 2 -> SINGLE_CALL
    decision_low_hour = scheduler.evaluate(_make_status(hourly_used=88), now_utc=now)
    assert decision_low_hour.mode == PollingMode.SINGLE_CALL


def test_dynamic_pacing_guard_widens_and_clamps_to_quota_reset() -> None:
    scheduler = AdaptiveScheduler()
    # 12:00 UTC -> 12h (43200s) left in UTC quota day, remaining peak/idle ticks > 100
    now = datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    remaining_ticks = scheduler.count_remaining_scheduled_ticks(now)
    assert remaining_ticks > 100

    # Suppose only 36 daily poll requests left (856 - 820 = 36 < remaining_ticks)
    # ceil(43200 / 36) = 1200s
    status = _make_status(daily_used=820, hourly_used=10)
    decision = scheduler.evaluate(status, now_utc=now)
    assert decision.pacing_guard_active is True
    assert decision.mode == PollingMode.SINGLE_CALL
    assert decision.interval_seconds == 1200

    # Exhausted daily poll budget (avail_daily == 0) -> clamped to min(remaining_seconds, 3600)
    exhausted = _make_status(daily_used=856, hourly_used=10)
    decision_zero = scheduler.evaluate(exhausted, now_utc=now)
    assert decision_zero.pacing_guard_active is True
    assert decision_zero.interval_seconds == 3600

    # Near midnight (10 minutes remaining = 600s) -> clamped to 600s so it wakes at reset
    near_midnight = datetime(2026, 12, 17, 23, 50, tzinfo=UTC)
    decision_midnight = scheduler.evaluate(exhausted, now_utc=near_midnight)
    assert decision_midnight.interval_seconds == 600
