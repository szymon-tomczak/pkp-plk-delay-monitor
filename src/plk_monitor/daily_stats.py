"""Daily punctuality aggregator (scheduled via config.yaml) and JSON summary generator."""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from plk_monitor.config import Settings
from plk_monitor.models import (
    DailyNetworkStats,
    DailyStats,
    QuotaStatus,
    RouteDelaySummary,
    TrainSnapshot,
    TrainStatus,
)
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.storage import StorageProtocol

if TYPE_CHECKING:
    from plk_monitor.api_contract import TrainDataProvider

logger = logging.getLogger(__name__)


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(tz=UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_schedule_time(schedule_time: str) -> time:
    """Parse HH:MM schedule string into a naive time object."""
    hour_str, minute_str = schedule_time.split(":", 1)
    return time(hour=int(hour_str), minute=int(minute_str))


def is_daily_report_due(
    now_utc: datetime,
    *,
    timezone_name: str,
    schedule_time: str,
    last_generated_date: str | None,
    catchup_cutoff_hour: int = 2,
) -> str | None:
    """Return local operating_date (YYYY-MM-DD) if daily report is due now, else None.

    Supports catching up a missed yesterday report during early-morning hours
    ``00:00 .. catchup_cutoff_hour`` when the process was down across ``schedule_time``.
    """
    local_dt = _ensure_utc(now_utc).astimezone(ZoneInfo(timezone_name))
    today = local_dt.date()
    today_str = today.isoformat()
    target_time = parse_schedule_time(schedule_time)
    if local_dt.time() >= target_time:
        return None if last_generated_date == today_str else today_str
    if local_dt.hour < catchup_cutoff_hour and last_generated_date is not None:
        yesterday_str = (today - timedelta(days=1)).isoformat()
        if last_generated_date < yesterday_str:
            return yesterday_str
    return None


def _collapse_unique_courses(
    snapshots: Sequence[TrainSnapshot],
) -> list[TrainSnapshot]:
    """Keep only the latest snapshot per unique train course (consistent with site_export)."""
    latest: dict[tuple[str, str, str, str], tuple[tuple[str, int], TrainSnapshot]] = {}
    for idx, snap in enumerate(snapshots):
        course_key = (
            snap.route_key,
            snap.operating_date,
            snap.schedule_id or "",
            snap.order_id or snap.train_number,
        )
        recency = (snap.recorded_at, idx)
        current = latest.get(course_key)
        if current is None or recency > current[0]:
            latest[course_key] = (recency, snap)
    return [entry[1] for entry in latest.values()]


def aggregate_daily_stats(
    snapshots: Sequence[TrainSnapshot],
    *,
    operating_date: str,
    on_time_threshold_minutes: int = 5,
    quota_used_today: int = 0,
    quota_cap_daily: int = 900,
    network_stats: DailyNetworkStats | None = None,
    generated_at_utc: datetime | None = None,
) -> DailyStats:
    """Aggregate delay_snapshots for operating_date into a unique-course DailyStats model."""
    courses = _collapse_unique_courses(snapshots)
    on_time_runs = 0
    delayed_runs = 0
    cancelled_runs = 0
    non_cancelled_delays: list[int] = []
    grouped: dict[str, list[TrainSnapshot]] = defaultdict(list)

    for snap in courses:
        grouped[snap.route_key].append(snap)
        if snap.train_status == TrainStatus.CANCELLED:
            cancelled_runs += 1
        elif snap.train_status == TrainStatus.SCHEDULED:
            continue
        else:
            clamped_delay = max(0, snap.effective_delay_minutes)
            non_cancelled_delays.append(clamped_delay)
            if clamped_delay <= on_time_threshold_minutes:
                on_time_runs += 1
            else:
                delayed_runs += 1

    evaluated_runs = on_time_runs + delayed_runs + cancelled_runs
    total_runs = len(courses)
    punctuality_percent = (
        round((on_time_runs / evaluated_runs) * 100.0, 1) if evaluated_runs > 0 else 0.0
    )
    mean_delay_minutes = (
        round(sum(non_cancelled_delays) / len(non_cancelled_delays), 2)
        if non_cancelled_delays
        else 0.0
    )
    max_delay_minutes = max(non_cancelled_delays, default=0)

    route_summaries: list[RouteDelaySummary] = []
    for route_key, group in grouped.items():
        ordered = sorted(group, key=lambda s: s.recorded_at)
        latest = ordered[-1]
        group_non_cancelled = [
            max(0, s.effective_delay_minutes)
            for s in ordered
            if s.train_status not in (TrainStatus.CANCELLED, TrainStatus.SCHEDULED)
        ]
        route_mean = (
            round(sum(group_non_cancelled) / len(group_non_cancelled), 2)
            if group_non_cancelled
            else 0.0
        )
        route_max = max(group_non_cancelled, default=0)
        route_cancelled = sum(1 for s in ordered if s.train_status == TrainStatus.CANCELLED)
        route_summaries.append(
            RouteDelaySummary(
                route_key=route_key,
                train_number=latest.train_number,
                station_name=latest.station_name,
                max_delay_minutes=route_max,
                mean_delay_minutes=route_mean,
                cancelled_count=route_cancelled,
            )
        )

    route_summaries.sort(
        key=lambda r: (
            -r.max_delay_minutes,
            -r.cancelled_count,
            -r.mean_delay_minutes,
            r.route_key,
        )
    )

    utc_dt = _ensure_utc(generated_at_utc)
    return DailyStats(
        operating_date=operating_date,
        total_runs=total_runs,
        on_time_runs=on_time_runs,
        delayed_runs=delayed_runs,
        cancelled_runs=cancelled_runs,
        punctuality_percent=punctuality_percent,
        mean_delay_minutes=mean_delay_minutes,
        max_delay_minutes=max_delay_minutes,
        quota_used_today=quota_used_today,
        quota_cap_daily=max(1, quota_cap_daily),
        top_delayed_routes=route_summaries[:3],
        network_stats=network_stats,
        generated_at_utc=utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


@dataclass(frozen=True, slots=True)
class DailyReportArtifacts:
    """Paths and content produced by DailyReportGenerator."""

    stats: DailyStats
    output_dir: Path
    stats_path: Path


class DailyReportGenerator:
    """Generates daily stats.json locally."""

    def __init__(
        self,
        settings: Settings,
        storage: StorageProtocol,
        *,
        budgeter: DualWindowBudgeter | None = None,
        provider: TrainDataProvider | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._settings = settings
        self._storage = storage
        self._budgeter = budgeter
        self._provider = provider
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))

    async def generate(
        self,
        *,
        operating_date: str | date | None = None,
        include_network_stats: bool = True,
    ) -> DailyReportArtifacts:
        """Aggregate snapshots for operating_date and write local daily artifacts."""
        now_utc = _ensure_utc(self._now_fn())
        app_tz = ZoneInfo(self._settings.TIMEZONE)

        if operating_date is None:
            target_date_str = now_utc.astimezone(app_tz).date().isoformat()
        elif isinstance(operating_date, date):
            target_date_str = operating_date.isoformat()
        else:
            target_date_str = date.fromisoformat(operating_date).isoformat()

        snapshots = self._storage.get_snapshots_for_date(target_date_str)

        network_stats: DailyNetworkStats | None = None
        if include_network_stats and self._provider is not None:
            can_fetch = self._budgeter is None or self._budgeter.can_acquire(
                RequestPurpose.STATISTICS,
                now_utc=now_utc,
            )
            if can_fetch:
                try:
                    network_stats = await self._provider.fetch_daily_statistics(
                        date.fromisoformat(target_date_str)
                    )
                except Exception as exc:
                    logger.warning(
                        "Optional /operations/statistics enrichment failed; using local DB",
                        extra={"operating_date": target_date_str, "error_type": type(exc).__name__},
                    )

        quota_status: QuotaStatus | None = (
            self._budgeter.get_status(now_utc=now_utc) if self._budgeter is not None else None
        )
        quota_used = quota_status.daily_used if quota_status is not None else 0
        quota_cap = (
            quota_status.daily_cap
            if quota_status is not None
            else self._settings.effective_daily_cap
        )

        stats = aggregate_daily_stats(
            snapshots,
            operating_date=target_date_str,
            on_time_threshold_minutes=self._settings.DAILY_ON_TIME_THRESHOLD_MINUTES,
            quota_used_today=quota_used,
            quota_cap_daily=quota_cap,
            network_stats=network_stats,
            generated_at_utc=now_utc,
        )

        day_dir = Path(self._settings.DAILY_STATS_OUTPUT_DIR) / target_date_str
        day_dir.mkdir(parents=True, exist_ok=True)

        stats_path = day_dir / "stats.json"

        stats_payload: dict[str, Any] = stats.model_dump(mode="json")
        stats_path.write_text(
            json.dumps(stats_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        logger.info(
            "Daily summary artifacts generated",
            extra={
                "operating_date": target_date_str,
                "total_runs": stats.total_runs,
                "punctuality_percent": stats.punctuality_percent,
                "output_dir": str(day_dir),
            },
        )
        return DailyReportArtifacts(
            stats=stats,
            output_dir=day_dir,
            stats_path=stats_path,
        )


__all__ = [
    "DailyReportArtifacts",
    "DailyReportGenerator",
    "aggregate_daily_stats",
    "is_daily_report_due",
    "parse_schedule_time",
]
