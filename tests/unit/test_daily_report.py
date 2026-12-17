"""Unit tests for DailyReportGenerator (23:15 Europe/Warsaw, 1200x675 PNG, <=280 tweet, JSON)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from plk_monitor.api_contract import MockPlkApiClient
from plk_monitor.config import Settings, TrackedRouteConfig
from plk_monitor.daily_stats import (
    CARD_HEIGHT,
    CARD_WIDTH,
    MAX_TWEET_LENGTH,
    DailyReportGenerator,
    aggregate_daily_stats,
    format_tweet,
    is_daily_report_due,
)
from plk_monitor.models import DailyNetworkStats, TrainSnapshot, TrainStatus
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
    assert stats.total_runs == 4
    assert stats.on_time_runs == 2  # +4m and +2m
    assert stats.delayed_runs == 1  # +22m
    assert stats.cancelled_runs == 1  # TLK 53102
    assert stats.punctuality_percent == 50.0
    assert stats.mean_delay_minutes == 9.33  # (22 + 4 + 2) / 3 non-cancelled
    assert stats.max_delay_minutes == 22
    assert stats.quota_used_today == 42
    assert stats.quota_cap_daily == 900
    assert len(stats.top_delayed_routes) == 3
    assert stats.top_delayed_routes[0].route_key == "WAW-KRK-IC1300"
    assert stats.top_delayed_routes[0].max_delay_minutes == 22
    assert stats.top_delayed_routes[0].mean_delay_minutes == 12.0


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
    tweet = format_tweet(stats)
    assert len(tweet) <= MAX_TWEET_LENGTH


def test_format_tweet_always_within_280_chars() -> None:
    stats = aggregate_daily_stats(
        [
            TrainSnapshot(
                route_key="LONG-ROUTE-01",
                train_number="EIP 12345678901234567890",
                station_id="33506",
                station_name="A" * 120,
                operating_date="2026-12-17",
                data_version="dv-1",
                train_status=TrainStatus.RUNNING,
                effective_delay_minutes=145,
                recorded_at="2026-12-17T12:00:00Z",
            )
        ],
        operating_date="2026-12-17",
        network_stats=DailyNetworkStats(
            operating_date=datetime(2026, 12, 17, tzinfo=UTC).date(),
            total_trains=4200,
            cancelled_count=30,
        ),
    )
    tweet = format_tweet(stats)
    assert len(tweet) <= MAX_TWEET_LENGTH
    assert "2026-12-17" in tweet
    assert "#PKPPLK" in tweet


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


async def test_daily_report_generator_creates_png_tweet_and_json(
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
    assert artifacts.tweet_path.exists()
    assert artifacts.card_path.exists()

    # Validate stats.json
    parsed_json = json.loads(artifacts.stats_path.read_text(encoding="utf-8"))
    assert parsed_json["operating_date"] == "2026-12-17"
    assert parsed_json["total_runs"] == 4
    assert parsed_json["on_time_runs"] == 2
    assert parsed_json["delayed_runs"] == 1
    assert parsed_json["cancelled_runs"] == 1
    assert parsed_json["punctuality_percent"] == 50.0
    assert parsed_json["quota_used_today"] == 2
    assert parsed_json["quota_cap_daily"] == 900
    assert parsed_json["network_stats"]["total_trains"] == 4200

    # Validate tweet.txt <= 280 chars
    tweet_content = artifacts.tweet_path.read_text(encoding="utf-8").strip()
    assert 0 < len(tweet_content) <= MAX_TWEET_LENGTH
    assert "50.0%" in tweet_content
    assert "IC 1300" in tweet_content

    # Validate 1200x675 RGB PNG
    with Image.open(artifacts.card_path) as img:
        assert img.format == "PNG"
        assert img.mode == "RGB"
        assert img.size == (CARD_WIDTH, CARD_HEIGHT)
