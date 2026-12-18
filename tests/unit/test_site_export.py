"""Unit tests for the honest SQLite -> JSON site exporter (no PKP PLK API access)."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest

from plk_monitor.config import Settings, TrackedRouteConfig
from plk_monitor.models import TrainSnapshot, TrainStatus
from plk_monitor.site_export import (
    SiteExportError,
    build_site_stats,
    export_site_stats,
)
from plk_monitor.storage import SqliteStorage

DAY = "2026-12-17"
NOW = datetime(2026, 12, 17, 21, 30, 0, tzinfo=UTC)


def _routes() -> list[TrackedRouteConfig]:
    return [
        TrackedRouteConfig(
            route_id="R-A",
            train_number="IC 1",
            carrier_code="IC",
            station_id="100",
            station_name="Stacja A",
        ),
        TrackedRouteConfig(
            route_id="R-B",
            train_number="EIP 2",
            carrier_code="IC",
            station_id="100",  # same station as R-A -> 2 routes, 1 station
            station_name="Stacja A",
        ),
        TrackedRouteConfig(
            route_id="R-C",
            train_number="TLK 3",
            carrier_code="IC",
            station_id="200",
            station_name="Stacja C",
        ),
    ]


def _snap(
    route_key: str,
    delay: int,
    *,
    data_version: str,
    recorded_at: str,
    operating_date: str = DAY,
    status: TrainStatus = TrainStatus.RUNNING,
    schedule_id: str | None = "S1",
    order_id: str | None = "1",
) -> TrainSnapshot:
    return TrainSnapshot(
        route_key=route_key,
        train_number="X",
        station_id="100",
        station_name="Stacja",
        operating_date=operating_date,
        schedule_id=schedule_id,
        order_id=order_id,
        data_version=data_version,
        train_status=status,
        arrival_delay_minutes=delay,
        departure_delay_minutes=delay,
        effective_delay_minutes=delay,
        recorded_at=recorded_at,
    )


@pytest.fixture
def db(temp_db: SqliteStorage) -> SqliteStorage:
    temp_db.sync_tracked_routes(_routes())
    return temp_db


def _build(db: SqliteStorage, **kwargs: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "demo_mode": True,
        "operating_date": date.fromisoformat(DAY),
        "now_utc": NOW,
    }
    params.update(kwargs)
    stats = build_site_stats(db.connection, **params)
    dumped: dict[str, Any] = stats.model_dump(mode="json")
    return dumped


def test_top_level_format_and_flags(db: SqliteStorage) -> None:
    doc = _build(db)
    assert set(doc) == {
        "schema_version",
        "demo_mode",
        "generated_at_utc",
        "operating_date",
        "methodology",
        "network_stats",
        "summary",
        "routes",
        "trains",
        "history",
    }
    assert doc["demo_mode"] is True
    assert doc["generated_at_utc"] == "2026-12-17T21:30:00Z"
    assert doc["operating_date"] == DAY
    assert _build(db, demo_mode=False)["demo_mode"] is False


def test_repeated_snapshots_of_one_course_are_counted_once(db: SqliteStorage) -> None:
    # One course (same schedule/order) observed under 3 data versions: 20 -> 12 -> 3 min.
    db.upsert_snapshot(_snap("R-A", 20, data_version="v1", recorded_at="2026-12-17T08:00:00Z"))
    db.upsert_snapshot(_snap("R-A", 12, data_version="v2", recorded_at="2026-12-17T09:00:00Z"))
    db.upsert_snapshot(_snap("R-A", 3, data_version="v3", recorded_at="2026-12-17T10:00:00Z"))

    summary = _build(db)["summary"]
    assert summary["total_snapshots"] == 3
    assert summary["unique_courses"] == 1
    # Latest snapshot (3 min) decides; naive row counting would report 2 delayed of 3.
    assert summary["punctual_courses"] == 1
    assert summary["delayed_courses"] == 0
    assert summary["punctuality_percent"] == 100.0
    assert summary["max_delay_minutes"] == 3
    assert summary["mean_delay_minutes"] == 3.0


def test_distinct_schedule_or_order_are_distinct_courses(db: SqliteStorage) -> None:
    db.upsert_snapshot(
        _snap("R-A", 1, data_version="v1", recorded_at="2026-12-17T08:00:00Z", schedule_id="S1")
    )
    db.upsert_snapshot(
        _snap("R-A", 30, data_version="v2", recorded_at="2026-12-17T09:00:00Z", schedule_id="S2")
    )
    db.upsert_snapshot(
        _snap(
            "R-A",
            2,
            data_version="v3",
            recorded_at="2026-12-17T10:00:00Z",
            schedule_id="S2",
            order_id="2",
        )
    )
    summary = _build(db)["summary"]
    assert summary["unique_courses"] == 3
    assert summary["total_snapshots"] == 3
    assert summary["delayed_courses"] == 1


def test_summary_math_cancelled_threshold_and_early_arrivals(db: SqliteStorage) -> None:
    db.upsert_snapshot(  # exactly at threshold -> punctual
        _snap("R-A", 5, data_version="v1", recorded_at="2026-12-17T08:00:00Z", schedule_id="A")
    )
    db.upsert_snapshot(  # one minute over -> delayed
        _snap("R-A", 6, data_version="v2", recorded_at="2026-12-17T08:00:00Z", schedule_id="B")
    )
    db.upsert_snapshot(  # early -> clamped to 0 (does not offset real delays)
        _snap("R-B", -4, data_version="v1", recorded_at="2026-12-17T08:00:00Z", schedule_id="C")
    )
    db.upsert_snapshot(  # cancelled: in denominator, excluded from mean/max
        _snap(
            "R-C",
            99,
            data_version="v1",
            recorded_at="2026-12-17T08:00:00Z",
            schedule_id="D",
            status=TrainStatus.CANCELLED,
        )
    )
    summary = _build(db)["summary"]
    assert summary["unique_courses"] == 4
    assert summary["punctual_courses"] == 2
    assert summary["delayed_courses"] == 1
    assert summary["cancelled_courses"] == 1
    assert summary["punctuality_percent"] == 50.0
    assert summary["mean_delay_minutes"] == 3.67  # (5 + 6 + 0) / 3
    assert summary["max_delay_minutes"] == 6


def test_empty_database_gives_nulls_not_fake_zeros(db: SqliteStorage) -> None:
    doc = _build(db)
    summary = doc["summary"]
    assert summary["unique_courses"] == 0
    assert summary["total_snapshots"] == 0
    assert summary["punctuality_percent"] is None
    assert summary["mean_delay_minutes"] is None
    assert summary["max_delay_minutes"] is None
    assert doc["history"] == []


def test_routes_list_is_complete_and_methodology_counts(db: SqliteStorage) -> None:
    db.upsert_snapshot(_snap("R-A", 22, data_version="v1", recorded_at="2026-12-17T08:00:00Z"))
    db.upsert_snapshot(_snap("R-A", 22, data_version="v2", recorded_at="2026-12-17T09:00:00Z"))

    doc = _build(db)
    routes = {r["route_key"]: r for r in doc["routes"]}
    assert list(routes) == ["R-A", "R-B", "R-C"]  # full list, not top-N
    assert routes["R-A"]["unique_courses"] == 1
    assert routes["R-A"]["total_snapshots"] == 2
    assert routes["R-A"]["delayed_courses"] == 1
    assert routes["R-A"]["latest_status"] == "Running"
    assert routes["R-A"]["last_recorded_at"] == "2026-12-17T09:00:00Z"
    assert routes["R-B"]["unique_courses"] == 0
    assert routes["R-B"]["punctuality_percent"] is None
    assert routes["R-B"]["latest_status"] is None

    method = doc["methodology"]
    assert method["on_time_threshold_minutes"] == 5
    assert method["monitored_routes"] == 3
    assert method["monitored_stations"] == 2  # distinct station_id: 100, 200
    assert "unikalny kurs" in method["counting_unit"]
    assert method["history_window_days"] == 14


def test_inactive_routes_are_not_listed(db: SqliteStorage) -> None:
    db.connection.execute("UPDATE tracked_routes SET is_active = 0 WHERE route_key = 'R-C';")
    doc = _build(db)
    assert [r["route_key"] for r in doc["routes"]] == ["R-A", "R-B"]
    assert doc["methodology"]["monitored_stations"] == 1


def test_inactive_route_snapshots_excluded_from_summary_trains_and_history(
    db: SqliteStorage,
) -> None:
    db.upsert_snapshot(_snap("R-A", 2, data_version="v1", recorded_at="2026-12-17T08:00:00Z"))
    db.upsert_snapshot(
        _snap("R-C", 15, data_version="v1", recorded_at="2026-12-17T08:05:00Z", order_id="1")
    )
    db.upsert_snapshot(
        _snap("R-C", 25, data_version="v1", recorded_at="2026-12-17T08:10:00Z", order_id="2")
    )
    db.connection.execute("UPDATE tracked_routes SET is_active = 0 WHERE route_key = 'R-C';")

    doc = _build(db)
    assert doc["summary"]["unique_courses"] == 1
    assert sum(r["unique_courses"] for r in doc["routes"]) == 1
    assert len(doc["trains"]) == 1
    assert doc["trains"][0]["route_key"] == "R-A"
    assert doc["history"][-1]["unique_courses"] == 1


def test_exports_more_than_250_unique_courses_without_truncation(db: SqliteStorage) -> None:
    for idx in range(300):
        db.upsert_snapshot(
            _snap(
                "R-A",
                idx % 10,
                data_version="v1",
                recorded_at="2026-12-17T08:00:00Z",
                schedule_id="S1",
                order_id=f"{idx:04d}",
            )
        )

    doc = _build(db)
    assert doc["summary"]["unique_courses"] == 300
    assert len(doc["trains"]) == 300


def test_scheduled_courses_not_counted_as_punctual_and_departure_mean_is_computed(
    db: SqliteStorage,
) -> None:
    now = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
    snaps = [
        # 1. Running, departing in future (+12 min) -> included in active departures & delayed KPI
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 101",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="S1",
            order_id="1",
            data_version="v1",
            train_status=TrainStatus.RUNNING,
            planned_arrival="2026-12-17T09:05:00Z",
            actual_arrival="2026-12-17T09:15:00Z",
            arrival_delay_minutes=10,
            planned_departure="2026-12-17T09:10:00Z",
            actual_departure="2026-12-17T09:22:00Z",
            departure_delay_minutes=12,
            effective_delay_minutes=12,
            recorded_at="2026-12-17T08:55:00Z",
        ),
        # 2. Scheduled future departure (+0m) -> excluded from punctual KPI, in active dep mean
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 102",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="S1",
            order_id="2",
            data_version="v1",
            train_status=TrainStatus.SCHEDULED,
            planned_arrival=None,
            actual_arrival=None,
            arrival_delay_minutes=0,
            planned_departure="2026-12-17T10:30:00Z",
            actual_departure=None,
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T08:55:00Z",
        ),
        # 3. Running, already departed 2h ago (+3m) -> punctual KPI, excluded from active dep
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 103",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="S1",
            order_id="3",
            data_version="v1",
            train_status=TrainStatus.RUNNING,
            planned_arrival="2026-12-17T06:55:00Z",
            actual_arrival="2026-12-17T06:58:00Z",
            arrival_delay_minutes=3,
            planned_departure="2026-12-17T07:00:00Z",
            actual_departure="2026-12-17T07:03:00Z",
            departure_delay_minutes=3,
            effective_delay_minutes=3,
            recorded_at="2026-12-17T08:55:00Z",
        ),
        # 4. Terminating arrival-only train (+20 min) -> delayed KPI, excluded from departures
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 104",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="S1",
            order_id="4",
            data_version="v1",
            train_status=TrainStatus.RUNNING,
            planned_arrival="2026-12-17T09:15:00Z",
            actual_arrival="2026-12-17T09:35:00Z",
            arrival_delay_minutes=20,
            planned_departure=None,
            actual_departure=None,
            departure_delay_minutes=0,
            effective_delay_minutes=20,
            recorded_at="2026-12-17T08:55:00Z",
        ),
        # 5. Cancelled future departure -> cancelled KPI, excluded from active dep mean
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 105",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="S1",
            order_id="5",
            data_version="v1",
            train_status=TrainStatus.CANCELLED,
            planned_departure="2026-12-17T11:00:00Z",
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T08:55:00Z",
        ),
    ]
    for s in snaps:
        db.upsert_snapshot(s)

    doc = _build(db, now_utc=now)
    summary = doc["summary"]
    assert summary["unique_courses"] == 5
    assert summary["scheduled_courses"] == 1
    assert summary["punctual_courses"] == 1  # IC 103 only (IC 102 Scheduled excluded!)
    assert summary["delayed_courses"] == 2  # IC 101, IC 104
    assert summary["cancelled_courses"] == 1  # IC 105
    # 1 punctual out of 4 evaluated (punctual + delayed + cancelled)
    assert summary["punctuality_percent"] == 25.0

    route_a = next(r for r in doc["routes"] if r["route_key"] == "R-A")
    assert route_a["arrivals_count"] == 3  # IC 101, 103, 104
    assert route_a["departures_count"] == 4  # IC 101, 102, 103, 105
    assert route_a["active_arrivals_count"] == 2  # IC 101 (09:15) and IC 104 (09:35) within 1h
    assert route_a["active_departures_count"] == 2  # IC 101 (+12) and IC 102 (+0)
    assert route_a["active_departures_mean_delay_minutes"] == 6.0

    by_num = {t["train_number"]: t for t in doc["trains"]}
    assert by_num["IC 101"]["planned_departure"] == "2026-12-17T09:10:00Z"
    assert by_num["IC 101"]["actual_departure"] == "2026-12-17T09:22:00Z"
    assert by_num["IC 101"]["departure_delay_minutes"] == 12
    assert by_num["IC 101"]["arrival_delay_minutes"] == 10
    assert by_num["IC 102"]["planned_arrival"] is None
    assert by_num["IC 102"]["arrival_delay_minutes"] is None
    assert by_num["IC 104"]["planned_departure"] is None
    assert by_num["IC 104"]["departure_delay_minutes"] is None


def test_history_window_ordering_and_missing_days(db: SqliteStorage) -> None:
    # Inside 7-day window: Dec 11..17. Dec 10 is outside. Dec 13-15 have no data.
    for day, delay in (("2026-12-10", 40), ("2026-12-11", 2), ("2026-12-12", 10), (DAY, 1)):
        db.upsert_snapshot(
            _snap(
                "R-A",
                delay,
                data_version=f"v-{day}",
                recorded_at=f"{day}T08:00:00Z",
                operating_date=day,
            )
        )
    # Second snapshot of the same course on Dec 12 must not add a course.
    db.upsert_snapshot(
        _snap(
            "R-A",
            10,
            data_version="v-b-2026-12-12",
            recorded_at="2026-12-12T09:00:00Z",
            operating_date="2026-12-12",
        )
    )

    history = _build(db, history_days=7)["history"]
    assert [h["date"] for h in history] == ["2026-12-11", "2026-12-12", DAY]
    assert history[1]["unique_courses"] == 1
    assert history[1]["total_snapshots"] == 2
    assert history[1]["delayed_courses"] == 1
    assert history[1]["punctuality_percent"] == 0.0

    wide = _build(db, history_days=14)["history"]
    assert [h["date"] for h in wide][0] == "2026-12-10"


@pytest.mark.parametrize("days", [0, 6, 15])
def test_history_days_bounds(db: SqliteStorage, days: int) -> None:
    with pytest.raises(ValueError, match="history_days"):
        _build(db, history_days=days)


def _settings(tmp_path: Path, project_root: Path, db_path: Path) -> Settings:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  demo_mode: true\n", encoding="utf-8")
    return Settings(
        DEMO_MODE=True,
        CONFIG_FILE=cfg,
        FIXTURES_DIR=project_root / "fixtures",
        DATABASE_URL=f"sqlite:///{db_path.as_posix()}",
        DAILY_ON_TIME_THRESHOLD_MINUTES=5,
    )


def test_export_writes_json_read_only_and_without_network(
    tmp_path: Path,
    project_root: Path,
    db: SqliteStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db.upsert_snapshot(_snap("R-A", 22, data_version="v1", recorded_at="2026-12-17T08:00:00Z"))
    db_path = tmp_path / "test_monitor.db"
    settings = _settings(tmp_path, project_root, db_path)

    def _no_network(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("site export must not open network connections")

    monkeypatch.setattr(socket.socket, "connect", _no_network)

    out = tmp_path / "site_dist" / "stats.json"
    result = export_site_stats(settings, out, now_utc=NOW)
    assert result == out
    assert not out.with_name("stats.json.tmp").exists()

    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["demo_mode"] is True
    assert doc["operating_date"] == DAY  # Europe/Warsaw date of NOW (22:30 local)
    assert doc["summary"]["unique_courses"] == 1
    assert len(doc["routes"]) == 3

    # Database is untouched by the exporter.
    count = db.connection.execute("SELECT COUNT(*) FROM delay_snapshots;").fetchone()[0]
    assert count == 1


def test_export_connection_is_read_only(tmp_path: Path, db: SqliteStorage) -> None:
    from plk_monitor.site_export import _open_read_only

    conn = _open_read_only(tmp_path / "test_monitor.db")
    try:
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM tracked_routes;")
    finally:
        conn.close()


def test_export_errors_for_missing_or_memory_database(tmp_path: Path, project_root: Path) -> None:
    settings = _settings(tmp_path, project_root, tmp_path / "missing.db")
    with pytest.raises(SiteExportError, match="not found"):
        export_site_stats(settings, tmp_path / "out.json", now_utc=NOW)
    assert not (tmp_path / "out.json").exists()

    memory = settings.model_copy(update={"DATABASE_URL": "sqlite:///:memory:"})
    with pytest.raises(SiteExportError, match="file-based"):
        export_site_stats(memory, tmp_path / "out.json", now_utc=NOW)


def test_export_cli_demo_end_to_end(
    tmp_path: Path,
    project_root: Path,
    db: SqliteStorage,
) -> None:
    db.upsert_snapshot(_snap("R-A", 8, data_version="v1", recorded_at="2026-12-17T08:00:00Z"))
    out = tmp_path / "web" / "stats.json"

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'test_monitor.db').as_posix()}"
    env["CONFIG_FILE"] = str(project_root / "config.yaml")
    env["FIXTURES_DIR"] = str(project_root / "fixtures")
    env["PLK_API_KEY"] = ""
    env["DEMO_MODE"] = "false"  # --demo must override

    proc = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "plk_monitor.site_export",
            "--demo",
            "--date",
            DAY,
            "--output",
            str(out),
        ],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "API calls=0" in proc.stdout
    doc = json.loads(out.read_text(encoding="utf-8"))
    assert doc["demo_mode"] is True
    assert doc["summary"]["delayed_courses"] == 1


def test_multiple_trains_same_station_and_same_data_version_do_not_overwrite(
    db: SqliteStorage,
) -> None:
    """Multiple trains on one station within the same data_version must all persist separately."""
    from plk_monitor.models import DailyNetworkStats

    trains = [
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 3100",
            train_name="KRAKUS",
            carrier_code="IC",
            station_id="80416",
            station_name="Kraków Główny",
            operating_date=DAY,
            schedule_id="2027",
            order_id="10001",
            data_version="dv-shared-1",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=18,
            departure_delay_minutes=18,
            effective_delay_minutes=18,
            recorded_at="2026-12-17T10:00:00Z",
        ),
        TrainSnapshot(
            route_key="R-A",
            train_number="REG 30512",
            train_name="BIESZCZADY",
            carrier_code="PR",
            station_id="80416",
            station_name="Kraków Główny",
            operating_date=DAY,
            schedule_id="2027",
            order_id="10002",
            data_version="dv-shared-1",
            train_status=TrainStatus.RUNNING,
            arrival_delay_minutes=3,
            departure_delay_minutes=3,
            effective_delay_minutes=3,
            recorded_at="2026-12-17T10:00:00Z",
        ),
        TrainSnapshot(
            route_key="R-A",
            train_number="SKA3 33402",
            train_name=None,
            carrier_code="KMŁ",
            station_id="80416",
            station_name="Kraków Główny",
            operating_date=DAY,
            schedule_id="2027",
            order_id="10003",
            data_version="dv-shared-1",
            train_status=TrainStatus.CANCELLED,
            arrival_delay_minutes=0,
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T10:00:00Z",
        ),
    ]
    for snap in trains:
        db.upsert_snapshot(snap)

    db.upsert_network_stats(
        DailyNetworkStats(
            operating_date=date(2026, 12, 17),
            total_trains=4321,
            cancelled_count=28,
            not_started_count=110,
            in_progress_count=315,
            completed_count=3868,
            partial_cancelled_count=4,
        )
    )

    row_count = db.connection.execute("SELECT COUNT(*) FROM delay_snapshots;").fetchone()[0]
    assert row_count == 3

    stats = build_site_stats(
        db.connection,
        demo_mode=False,
        operating_date=date(2026, 12, 17),
        now_utc=NOW,
    )
    assert stats.summary.unique_courses == 3
    assert stats.summary.punctual_courses == 1
    assert stats.summary.delayed_courses == 1
    assert stats.summary.cancelled_courses == 1
    assert stats.summary.max_delay_minutes == 18

    assert len(stats.trains) == 3
    assert [t.train_number for t in stats.trains] == ["SKA3 33402", "IC 3100", "REG 30512"]
    assert {t.carrier_code for t in stats.trains} == {"IC", "PR", "KMŁ"}
    assert stats.trains[1].train_name == "KRAKUS"
    assert stats.trains[2].train_name == "BIESZCZADY"

    route_a = next(r for r in stats.routes if r.route_key == "R-A")
    assert route_a.unique_courses == 3
    assert set(route_a.carriers) == {"IC", "PR", "KMŁ"}
    assert set(route_a.sample_trains) == {"IC 3100", "REG 30512", "SKA3 33402"}

    assert stats.network_stats is not None
    assert stats.network_stats.total_trains == 4321
    assert stats.network_stats.in_progress_count == 315
    assert stats.network_stats.cancelled_count == 28
    assert "Małopolska" in stats.methodology.monitored_scope
    assert "Kraków–Krosno" in stats.methodology.monitored_scope


def test_legacy_delay_snapshots_migration_preserves_rows_and_enables_multi_train(
    tmp_path: Path,
) -> None:
    """Existing monitor_live.db with legacy UNIQUE(route_id, operating_date, data_version)
    must migrate cleanly without losing existing snapshots.
    """
    db_path = tmp_path / "legacy_live.db"
    raw = sqlite3.connect(db_path)
    raw.executescript(
        """
        CREATE TABLE tracked_routes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            route_key TEXT NOT NULL UNIQUE,
            train_number TEXT NOT NULL,
            carrier_code TEXT,
            station_id TEXT NOT NULL,
            station_name TEXT NOT NULL,
            schedule_id TEXT,
            order_id TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE delay_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            route_id INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
            operating_date TEXT NOT NULL,
            schedule_id TEXT,
            order_id TEXT,
            data_version TEXT NOT NULL,
            train_status TEXT NOT NULL,
            planned_arrival TEXT,
            actual_arrival TEXT,
            arrival_delay_minutes INTEGER NOT NULL DEFAULT 0,
            planned_departure TEXT,
            actual_departure TEXT,
            departure_delay_minutes INTEGER NOT NULL DEFAULT 0,
            effective_delay_minutes INTEGER NOT NULL,
            recorded_at TEXT NOT NULL,
            UNIQUE (route_id, operating_date, data_version)
        );
        INSERT INTO tracked_routes (
            route_key, train_number, carrier_code, station_id, station_name,
            schedule_id, order_id, is_active, created_at, updated_at
        ) VALUES (
            'ST-80416', 'IC 3100', 'IC', '80416', 'Kraków Główny',
            NULL, NULL, 1, '2026-12-16T08:00:00Z', '2026-12-16T08:00:00Z'
        );
        INSERT INTO delay_snapshots (
            route_id, operating_date, schedule_id, order_id, data_version,
            train_status, arrival_delay_minutes, departure_delay_minutes,
            effective_delay_minutes, recorded_at
        ) VALUES (
            1, '2026-12-16', '2027', '111', 'dv-old-1',
            'Running', 9, 9, 9, '2026-12-16T10:00:00Z'
        );
        """
    )
    raw.commit()
    raw.close()

    storage = SqliteStorage(f"sqlite:///{db_path.as_posix()}")
    try:
        storage.initialize()
        # Legacy row preserved and backfilled
        old_rows = storage.get_snapshots_for_date("2026-12-16")
        assert len(old_rows) == 1
        assert old_rows[0].train_number == "IC 3100"
        assert old_rows[0].carrier_code == "IC"
        assert old_rows[0].effective_delay_minutes == 9

        # Now insert two distinct trains on same station & same data_version
        for order_id, tnum, carrier in (("201", "REG 30510", "PR"), ("202", "SKA1 33100", "KMŁ")):
            storage.upsert_snapshot(
                TrainSnapshot(
                    route_key="ST-80416",
                    train_number=tnum,
                    carrier_code=carrier,
                    station_id="80416",
                    station_name="Kraków Główny",
                    operating_date="2026-12-17",
                    schedule_id="2027",
                    order_id=order_id,
                    data_version="dv-new-1",
                    train_status=TrainStatus.RUNNING,
                    arrival_delay_minutes=2,
                    departure_delay_minutes=2,
                    effective_delay_minutes=2,
                    recorded_at="2026-12-17T09:00:00Z",
                )
            )
        new_rows = storage.get_snapshots_for_date("2026-12-17")
        assert len(new_rows) == 2
        assert {r.train_number for r in new_rows} == {"REG 30510", "SKA1 33100"}
    finally:
        storage.close()


def test_site_export_enriches_stale_station_placeholder_from_schedule_metadata(
    db: SqliteStorage,
) -> None:
    """When delay_snapshots stored a station placeholder before /schedules synced,
    site_export must backfill train_number, train_name, and carrier_code from schedule_metadata.
    """
    from plk_monitor.models import ScheduleTrainMeta

    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="Tarnow",
            train_name=None,
            carrier_code=None,
            station_id="80630",
            station_name="Tarnów",
            operating_date=DAY,
            schedule_id="2027",
            order_id="33100",
            data_version="dv-before-sched",
            train_status=TrainStatus.SCHEDULED,
            planned_departure="2026-12-17T17:52:00Z",
            departure_delay_minutes=5,
            effective_delay_minutes=5,
            recorded_at="2026-12-17T17:40:00Z",
        )
    )
    db.upsert_schedule_metadata(
        [
            ScheduleTrainMeta(
                schedule_id="2027",
                order_id="33100",
                train_number="IC 33100",
                train_name="MALINOWSKI",
                carrier_code="IC",
                commercial_category="IC",
                origin_station="Przemyśl Główny",
                destination_station="Warszawa Wschodnia",
            )
        ]
    )

    doc = _build(db)
    assert len(doc["trains"]) == 1
    train = doc["trains"][0]
    assert train["train_number"] == "IC 33100"
    assert train["train_name"] == "MALINOWSKI"
    assert train["carrier_code"] == "IC"
    assert train["origin_station"] == "Przemyśl Główny"
    assert train["destination_station"] == "Warszawa Wschodnia"


def test_duplicate_train_revisions_at_same_planned_time_are_deduplicated(
    db: SqliteStorage,
) -> None:
    """Two schedule/order revisions of the same train at the same station and planned time
    must collapse into a single course keeping the latest snapshot and summing snapshot counts.
    """
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="EIC 1612",
            train_name="LECH (EX02)",
            carrier_code="IC",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="1001",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            planned_departure="2026-12-17T18:04:00Z",
            departure_delay_minutes=4,
            effective_delay_minutes=4,
            recorded_at="2026-12-17T16:48:00Z",
        )
    )
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="EIC 1612",
            train_name="LECH (EX02)",
            carrier_code="IC",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="1002",
            data_version="dv-2",
            train_status=TrainStatus.RUNNING,
            planned_departure="2026-12-17T18:04:00Z",
            departure_delay_minutes=12,
            effective_delay_minutes=12,
            recorded_at="2026-12-17T17:40:00Z",
        )
    )
    # Different planned time for same train number must remain distinct
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="EIC 1612",
            train_name="LECH (EX02)",
            carrier_code="IC",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="1003",
            data_version="dv-2",
            train_status=TrainStatus.SCHEDULED,
            planned_departure="2026-12-17T20:04:00Z",
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T17:40:00Z",
        )
    )

    doc = _build(db)
    assert doc["summary"]["unique_courses"] == 2
    assert len(doc["trains"]) == 2
    by_dep = {t["planned_departure"]: t for t in doc["trains"]}
    assert by_dep["2026-12-17T18:04:00Z"]["delay_minutes"] == 12
    assert by_dep["2026-12-17T18:04:00Z"]["last_recorded_at"] == "2026-12-17T17:40:00Z"
    assert by_dep["2026-12-17T18:04:00Z"]["snapshots_count"] == 2
    assert by_dep["2026-12-17T20:04:00Z"]["snapshots_count"] == 1


def test_terminating_and_originating_synthetic_actual_times_are_not_misclassified(
    db: SqliteStorage,
) -> None:
    """Terminating train with synthetic actual_departure (and planned_departure=None) must NOT
    count as a departure; originating train with synthetic actual_arrival (and planned_arrival=None)
    must NOT count as an arrival.
    """
    from plk_monitor.models import ScheduleTrainMeta

    now = datetime(2026, 12, 17, 20, 30, 0, tzinfo=UTC)
    db.upsert_schedule_metadata(
        [
            ScheduleTrainMeta(
                schedule_id="2027",
                order_id="519016002",
                train_number="IC 30111",
                train_name="WETLINA (P22)",
                carrier_code="IC",
                origin_station="Kraków Główny",
                destination_station="Stacja A",
            ),
            ScheduleTrainMeta(
                schedule_id="2027",
                order_id="330352243",
                train_number="IC 33110",
                train_name="WETLINA (P22)",
                carrier_code="IC",
                origin_station="Stacja A",
                destination_station="Kraków Główny",
            ),
        ]
    )
    # Terminating at Stacja A: planned_arrival set, planned_departure=None, synthetic actual_dep
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 30111",
            train_name="WETLINA (P22)",
            carrier_code="IC",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="519016002",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            planned_arrival="2026-12-17T20:58:00Z",
            actual_arrival="2026-12-17T21:06:00Z",
            arrival_delay_minutes=8,
            planned_departure=None,
            actual_departure="2026-12-17T21:08:00Z",
            departure_delay_minutes=0,
            effective_delay_minutes=8,
            recorded_at="2026-12-17T20:27:00Z",
        )
    )
    # Originating at Stacja A: planned_arrival None, synthetic actual_arrival, planned_departure set
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 33110",
            train_name="WETLINA (P22)",
            carrier_code="IC",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="330352243",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            planned_arrival=None,
            actual_arrival="2026-12-17T20:50:00Z",
            arrival_delay_minutes=0,
            planned_departure="2026-12-17T21:00:00Z",
            actual_departure="2026-12-17T21:04:00Z",
            departure_delay_minutes=4,
            effective_delay_minutes=4,
            recorded_at="2026-12-17T20:27:00Z",
        )
    )

    doc = _build(db, now_utc=now)
    route_a = next(r for r in doc["routes"] if r["route_key"] == "R-A")
    assert route_a["arrivals_count"] == 1
    assert route_a["departures_count"] == 1
    assert route_a["active_arrivals_count"] == 1
    assert route_a["active_departures_count"] == 1
    assert route_a["active_departures_mean_delay_minutes"] == 4.0

    by_num = {t["train_number"]: t for t in doc["trains"]}
    assert by_num["IC 30111"]["arrival_delay_minutes"] == 8
    assert by_num["IC 30111"]["planned_departure"] is None
    assert by_num["IC 30111"]["actual_departure"] is None
    assert by_num["IC 30111"]["departure_delay_minutes"] is None
    assert by_num["IC 33110"]["planned_arrival"] is None
    assert by_num["IC 33110"]["actual_arrival"] is None
    assert by_num["IC 33110"]["arrival_delay_minutes"] is None
    assert by_num["IC 33110"]["departure_delay_minutes"] == 4


def test_revisions_with_shifted_arrival_and_same_departure_collapse_cleanly(
    db: SqliteStorage,
) -> None:
    """Two revisions with identical planned_departure and shifted planned_arrival must collapse."""
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 63100",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="101",
            data_version="dv-1",
            train_status=TrainStatus.RUNNING,
            planned_arrival="2026-12-17T09:49:00Z",
            planned_departure="2026-12-17T09:54:00Z",
            departure_delay_minutes=5,
            effective_delay_minutes=5,
            recorded_at="2026-12-17T09:30:00Z",
        )
    )
    db.upsert_snapshot(
        TrainSnapshot(
            route_key="R-A",
            train_number="IC 63100",
            station_id="100",
            station_name="Stacja A",
            operating_date=DAY,
            schedule_id="2027",
            order_id="102",
            data_version="dv-2",
            train_status=TrainStatus.COMPLETED,
            planned_arrival="2026-12-17T09:50:24Z",
            planned_departure="2026-12-17T09:54:00Z",
            departure_delay_minutes=0,
            effective_delay_minutes=0,
            recorded_at="2026-12-17T10:00:00Z",
        )
    )

    doc = _build(db)
    assert doc["summary"]["unique_courses"] == 1
    assert len(doc["trains"]) == 1
    assert doc["trains"][0]["status"] == "Completed"
    assert doc["trains"][0]["snapshots_count"] == 2
