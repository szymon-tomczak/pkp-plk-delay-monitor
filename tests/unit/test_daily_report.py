"""Unit tests for DailyReportGenerator (10:00 default Europe/Warsaw, JSON summary)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from plk_monitor.api_contract import MockPlkApiClient
from plk_monitor.config import Settings, TrackedRouteConfig
from plk_monitor.daily_stats import (
    DailyReportGenerator,
    aggregate_daily_stats,
    is_daily_report_due,
)
from plk_monitor.models import TrainSnapshot, TrainStatus
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.storage import SqliteStorage


def _make_settings(tmp_path: Path, fixtures_dir: Path) -> Settings:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  demo_mode: true\n", encoding="utf-8")
    return Settings(
        DEMO_MODE=True,
        CONFIG_FILE=cfg,
        FIXTURES_DIR=fixtures_dir,
        DAILY_STATS_OUTPUT_DIR=tmp_path / "output" / "daily_stats",
        DAILY_STATS_SCHEDULE_TIME="23:15",
        DAILY_ON_TIME_THRESHOLD_MINUTES=5,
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
            TrackedRouteConfig(
                route_id="POZ-WRO-TLK53102",
                train_number="TLK 53102",
                carrier_code="IC",
                station_id="53000",
                station_name="Poznan Glowny -> Wroclaw Glowny",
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
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=22,
            departure_delay_minutes=22,
            effective_delay_minutes=22,
            recorded_at="2026-12-17T08:01:30Z",
        ),
        TrainSnapshot(
            route_key="GDN-WAW-EIP3500",
            train_number="EIP 3500",
            station_id="13900",
            station_name="Gdansk Glowny -> Warszawa Centralna",
            operating_date="2026-12-17",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=4,
            departure_delay_minutes=4,
            effective_delay_minutes=4,
            recorded_at="2026-12-17T08:01:30Z",
        ),
        TrainSnapshot(
            route_key="POZ-WRO-TLK53102",
            train_number="TLK 53102",
            station_id="53000",
            station_name="Poznan Glowny -> Wroclaw Glowny",
            operating_date="2026-12-17",
            data_version="dv-1",
            train_status=TrainStatus.CANCELLED,
            arrival_delay_minutes=0,
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T08:01:30Z",
        ),
        TrainSnapshot(
            route_key="WAW-KRK-IC1300",
            train_number="IC 1300",
            station_id="33506",
            station_name="Warszawa Centralna -> Krakow Glowny",
            operating_date="2026-12-17",
            data_version="dv-2",
            train_status=TrainStatus.COMPLETED,
            arrival_delay_minutes=2,
            departure_delay_minutes=2,
            effective_delay_minutes=2,
            recorded_at="2026-12-17T10:00:00Z",
        ),
    ]


def test_aggregate_daily_stats_punctuality_math() -> None:
    stats = aggregate_daily_stats(
        _sample_snapshots(),
        operating_date="2026-12-17",
        on_time_threshold_minutes=5,
        quota_used_today=42,
        quota_cap_daily=900,
    )
    # WAW-KRK-IC1300 appears twice (dv-1 +22m -> dv-2 +2m); unique-course dedup keeps latest (+2m).
    assert stats.total_runs == 3
    assert stats.on_time_runs == 2  # +2m (IC 1300) and +4m (EIP 3500)
    assert stats.delayed_runs == 0
    assert stats.cancelled_runs == 1  # TLK 53102
    assert stats.punctuality_percent == 66.7
    assert stats.mean_delay_minutes == 3.0  # (2 + 4) / 2 non-cancelled
    assert stats.max_delay_minutes == 4
    assert stats.quota_used_today == 42
    assert stats.quota_cap_daily == 900
    assert len(stats.top_delayed_routes) == 3
    assert stats.top_delayed_routes[0].route_key == "GDN-WAW-EIP3500"
    assert stats.top_delayed_routes[0].max_delay_minutes == 4
    assert stats.top_delayed_routes[0].mean_delay_minutes == 4.0


def test_aggregate_daily_stats_excludes_scheduled_clamps_early_and_ignores_cancelled_max() -> None:
    route = "WAW-KRK-IC1300"
    snaps = [
        TrainSnapshot(
            route_key=route,
            train_number="IC 1300",
            station_id="33506",
            station_name="Warszawa",
            operating_date="2026-12-17",
            schedule_id="S1",
            order_id="1",
            data_version="dv-1",
            train_status=TrainStatus.SCHEDULED,
            arrival_delay_minutes=0,
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T08:00:00Z",
        ),
        TrainSnapshot(
            route_key=route,
            train_number="IC 1301",
            station_id="33506",
            station_name="Warszawa",
            operating_date="2026-12-17",
            schedule_id="S1",
            order_id="2",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=-5,
            departure_delay_minutes=-5,
            effective_delay_minutes=-5,
            recorded_at="2026-12-17T08:00:00Z",
        ),
        TrainSnapshot(
            route_key=route,
            train_number="IC 1302",
            station_id="33506",
            station_name="Warszawa",
            operating_date="2026-12-17",
            schedule_id="S1",
            order_id="3",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=10,
            departure_delay_minutes=10,
            effective_delay_minutes=10,
            recorded_at="2026-12-17T08:00:00Z",
        ),
        TrainSnapshot(
            route_key=route,
            train_number="IC 1303",
            station_id="33506",
            station_name="Warszawa",
            operating_date="2026-12-17",
            schedule_id="S1",
            order_id="4",
            data_version="dv-1",
            train_status=TrainStatus.CANCELLED,
            arrival_delay_minutes=99,
            departure_delay_minutes=99,
            effective_delay_minutes=99,
            recorded_at="2026-12-17T08:00:00Z",
        ),
    ]
    stats = aggregate_daily_stats(snaps, operating_date="2026-12-17", on_time_threshold_minutes=5)
    assert stats.total_runs == 4
    assert stats.on_time_runs == 1  # early (-5 -> 0); Scheduled excluded
    assert stats.delayed_runs == 1  # +10m
    assert stats.cancelled_runs == 1
    assert stats.punctuality_percent == 33.3  # 1 / (1 + 1 + 1)
    assert stats.mean_delay_minutes == 5.0  # (0 + 10) / 2
    assert stats.max_delay_minutes == 10  # cancelled 99m excluded


def test_aggregate_empty_snapshots() -> None:
    stats = aggregate_daily_stats([], operating_date="2026-12-17")
    assert stats.total_runs == 0
    assert stats.on_time_runs == 0
    assert stats.delayed_runs == 0
    assert stats.cancelled_runs == 0
    assert stats.punctuality_percent == 0.0
    assert stats.mean_delay_minutes == 0.0
    assert stats.max_delay_minutes == 0
    assert stats.top_delayed_routes == []


def test_is_daily_report_due_europe_warsaw_schedule() -> None:
    # 2026-12-17 is CET (UTC+1): 22:14 UTC == 23:14 Warsaw (not due)
    before_utc = datetime(2026, 12, 17, 22, 14, tzinfo=UTC)
    assert (
        is_daily_report_due(
            before_utc,
            timezone_name="Europe/Warsaw",
            schedule_time="23:15",
            last_generated_date=None,
        )
        is None
    )

    # 22:15 UTC == 23:15 Warsaw (due)
    at_utc = datetime(2026, 12, 17, 22, 15, tzinfo=UTC)
    assert (
        is_daily_report_due(
            at_utc,
            timezone_name="Europe/Warsaw",
            schedule_time="23:15",
            last_generated_date=None,
        )
        == "2026-12-17"
    )

    # Already generated today -> None
    assert (
        is_daily_report_due(
            at_utc,
            timezone_name="Europe/Warsaw",
            schedule_time="23:15",
            last_generated_date="2026-12-17",
        )
        is None
    )

    # Missed yesterday's report -> caught up during 00:00..02:00 local window
    early_next_day_utc = datetime(2026, 12, 18, 0, 30, tzinfo=UTC)  # 01:30 Warsaw
    assert (
        is_daily_report_due(
            early_next_day_utc,
            timezone_name="Europe/Warsaw",
            schedule_time="23:15",
            last_generated_date="2026-12-16",
        )
        == "2026-12-17"
    )


def test_is_daily_report_due_10am_warsaw_cet_and_cest() -> None:
    # Winter (CET = UTC+1): 08:59 UTC == 09:59 Warsaw (not due), 09:00 UTC == 10:00 (due)
    assert (
        is_daily_report_due(
            datetime(2026, 12, 19, 8, 59, tzinfo=UTC),
            timezone_name="Europe/Warsaw",
            schedule_time="10:00",
            last_generated_date="2026-12-18",
        )
        is None
    )
    assert (
        is_daily_report_due(
            datetime(2026, 12, 19, 9, 0, tzinfo=UTC),
            timezone_name="Europe/Warsaw",
            schedule_time="10:00",
            last_generated_date="2026-12-18",
        )
        == "2026-12-19"
    )
    assert (
        is_daily_report_due(
            datetime(2026, 12, 19, 13, 10, tzinfo=UTC),
            timezone_name="Europe/Warsaw",
            schedule_time="10:00",
            last_generated_date="2026-12-19",
        )
        is None
    )

    # Summer (CEST = UTC+2): 07:59 UTC == 09:59 Warsaw (not due), 08:00 UTC == 10:00 (due)
    assert (
        is_daily_report_due(
            datetime(2026, 7, 15, 7, 59, tzinfo=UTC),
            timezone_name="Europe/Warsaw",
            schedule_time="10:00",
            last_generated_date="2026-07-14",
        )
        is None
    )
    assert (
        is_daily_report_due(
            datetime(2026, 7, 15, 8, 0, tzinfo=UTC),
            timezone_name="Europe/Warsaw",
            schedule_time="10:00",
            last_generated_date="2026-07-14",
        )
        == "2026-07-15"
    )

    # Fresh DB (None) at 01:30 Warsaw must not emit empty yesterday report
    assert (
        is_daily_report_due(
            datetime(2026, 12, 19, 0, 30, tzinfo=UTC),
            timezone_name="Europe/Warsaw",
            schedule_time="10:00",
            last_generated_date=None,
        )
        is None
    )


async def test_daily_report_generator_creates_json_only(
    tmp_path: Path,
    temp_db: SqliteStorage,
    project_root: Path,
) -> None:
    settings = _make_settings(tmp_path, project_root / "fixtures")
    temp_db.sync_tracked_routes(settings.tracked_routes)
    for snap in _sample_snapshots():
        temp_db.upsert_snapshot(snap)

    now_utc = datetime(2026, 12, 17, 22, 15, 0, tzinfo=UTC)  # 23:15 Europe/Warsaw
    budgeter = DualWindowBudgeter.from_settings(
        temp_db.connection, settings, now_fn=lambda: now_utc
    )
    budgeter.acquire(RequestPurpose.VERSION_CHECK, now_utc=now_utc)
    budgeter.acquire(RequestPurpose.DELTA_FETCH, now_utc=now_utc)

    provider = MockPlkApiClient(settings.FIXTURES_DIR, tracked_routes=settings.tracked_routes)
    generator = DailyReportGenerator(
        settings,
        temp_db,
        budgeter=budgeter,
        provider=provider,
        now_fn=lambda: now_utc,
    )

    artifacts = await generator.generate()

    assert artifacts.output_dir == settings.DAILY_STATS_OUTPUT_DIR / "2026-12-17"
    assert artifacts.stats_path.exists()
    assert not (artifacts.output_dir / "tweet.txt").exists()
    assert not (artifacts.output_dir / "summary_card.png").exists()

    # Validate stats.json (unique courses: 3)
    parsed_json = json.loads(artifacts.stats_path.read_text(encoding="utf-8"))
    assert parsed_json["operating_date"] == "2026-12-17"
    assert parsed_json["total_runs"] == 3
    assert parsed_json["on_time_runs"] == 2
    assert parsed_json["delayed_runs"] == 0
    assert parsed_json["cancelled_runs"] == 1
    assert parsed_json["punctuality_percent"] == 66.7
    assert parsed_json["quota_used_today"] == 2
    assert parsed_json["quota_cap_daily"] == 900
    assert parsed_json["network_stats"]["total_trains"] == 4200
