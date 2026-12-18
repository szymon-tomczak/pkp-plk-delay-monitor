"""Honest, read-only SQLite -> JSON exporter for the static web layer (site_dist/stats.json).

Reads ONLY the local SQLite database (opened read-only). It never imports or calls the PKP PLK
API client, never touches the quota ledger and never reads or writes the API key.

Counting unit: one *unique course per operating day*, not one stored snapshot. The poller stores
a new ``delay_snapshots`` row for every new upstream ``data_version`` and train course
(``schedule_id`` + ``order_id``), so a single train usually has many rows per day. Counting rows
would massively over-weight long-running or often-updated trains.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from plk_monitor.config import Settings, load_settings

SCHEMA_VERSION = 1
DEFAULT_OUTPUT_PATH = Path("site_dist") / "stats.json"
MIN_HISTORY_DAYS = 7
MAX_HISTORY_DAYS = 14
DEFAULT_HISTORY_DAYS = 14
MAX_EXPORTED_TRAINS: int | None = None

MONITORED_SCOPE_DESCRIPTION = (
    "Monitorowany obszar: Małopolska, Podkarpacie (w tym kierunek Kraków–Krosno) "
    "oraz węzeł Warszawa Zachodnia — wszyscy przewoźnicy: IC, REGIO, KMŁ i inni."
)

_CANCELLED = "Cancelled"


class SiteExportError(RuntimeError):
    """Raised when the local database cannot be exported."""


class Methodology(BaseModel):
    """How the numbers were computed (displayed verbatim by the web page)."""

    model_config = ConfigDict(frozen=True)

    on_time_threshold_minutes: int
    monitored_stations: int
    monitored_routes: int
    monitored_scope: str = MONITORED_SCOPE_DESCRIPTION
    counting_unit: str
    course_key: list[str]
    delay_basis: str
    history_window_days: int
    notes: list[str]


class Aggregate(BaseModel):
    """Aggregates over unique courses (shared by summary, routes and history)."""

    model_config = ConfigDict(frozen=True)

    unique_courses: int = Field(ge=0)
    punctual_courses: int = Field(ge=0)
    delayed_courses: int = Field(ge=0)
    cancelled_courses: int = Field(ge=0)
    punctuality_percent: float | None
    mean_delay_minutes: float | None
    max_delay_minutes: int | None
    total_snapshots: int = Field(ge=0)


class RouteStats(Aggregate):
    """Per-station/route aggregate for the operating date (every active tracked route is listed)."""

    route_key: str
    train_number: str
    carrier_code: str | None
    station_name: str
    latest_status: str | None
    last_recorded_at: str | None
    carriers: list[str] = Field(default_factory=list)
    sample_trains: list[str] = Field(default_factory=list)


class TrainCourseStats(BaseModel):
    """Per-train unique course record exported for the monitored stations."""

    model_config = ConfigDict(frozen=True)

    course_id: str
    route_key: str
    station_name: str
    train_number: str
    train_name: str | None = None
    carrier_code: str | None = None
    status: str
    delay_minutes: int | None
    is_delayed: bool
    is_cancelled: bool
    snapshots_count: int = Field(ge=1)
    last_recorded_at: str


class NetworkStatsExport(BaseModel):
    """Nationwide daily statistics from /api/v1/operations/statistics (persisted in SQLite)."""

    model_config = ConfigDict(frozen=True)

    operating_date: str
    total_trains: int = Field(ge=0)
    not_started_count: int | None = None
    in_progress_count: int | None = None
    completed_count: int | None = None
    cancelled_count: int = Field(ge=0)
    partial_cancelled_count: int | None = None
    updated_at: str | None = None


class HistoryDay(Aggregate):
    """One calendar day of the trailing history window (only days present in the DB)."""

    date: str


class SiteStats(BaseModel):
    """Top-level document written to site_dist/stats.json."""

    model_config = ConfigDict(frozen=True)

    schema_version: int
    demo_mode: bool
    generated_at_utc: str
    operating_date: str
    methodology: Methodology
    network_stats: NetworkStatsExport | None = None
    summary: Aggregate
    routes: list[RouteStats]
    trains: list[TrainCourseStats] = Field(default_factory=list)
    history: list[HistoryDay]


@dataclass(frozen=True, slots=True)
class _SnapshotRow:
    row_id: int
    route_key: str
    station_name: str
    operating_date: str
    schedule_id: str
    order_id: str
    train_number: str
    train_name: str | None
    carrier_code: str | None
    status: str
    delay_minutes: int
    recorded_at: str

    @property
    def course_key(self) -> tuple[str, str, str, str]:
        return (self.route_key, self.operating_date, self.schedule_id, self.order_id)

    @property
    def recency(self) -> tuple[str, int]:
        return (self.recorded_at, self.row_id)


def _collapse_courses(
    rows: Sequence[_SnapshotRow],
) -> tuple[dict[tuple[str, str, str, str], _SnapshotRow], dict[tuple[str, str, str, str], int]]:
    latest: dict[tuple[str, str, str, str], _SnapshotRow] = {}
    counts: dict[tuple[str, str, str, str], int] = {}
    for row in rows:
        key = row.course_key
        counts[key] = counts.get(key, 0) + 1
        current = latest.get(key)
        if current is None or row.recency > current.recency:
            latest[key] = row
    return latest, counts


def _aggregate(rows: Sequence[_SnapshotRow], threshold: int) -> Aggregate:
    """Collapse snapshot rows into unique courses (latest snapshot wins) and aggregate them."""
    latest, _ = _collapse_courses(rows)

    punctual = delayed = cancelled = 0
    delays: list[int] = []
    for course in latest.values():
        if course.status == _CANCELLED:
            cancelled += 1
            continue
        delay = max(0, course.delay_minutes)  # early arrivals do not offset real delays
        delays.append(delay)
        if delay <= threshold:
            punctual += 1
        else:
            delayed += 1

    unique = len(latest)
    return Aggregate(
        unique_courses=unique,
        punctual_courses=punctual,
        delayed_courses=delayed,
        cancelled_courses=cancelled,
        punctuality_percent=round(punctual / unique * 100.0, 1) if unique else None,
        mean_delay_minutes=round(sum(delays) / len(delays), 2) if delays else None,
        max_delay_minutes=max(delays) if delays else None,
        total_snapshots=len(rows),
    )


def _build_train_courses(
    rows: Sequence[_SnapshotRow],
    threshold: int,
    *,
    max_items: int | None = MAX_EXPORTED_TRAINS,
) -> list[TrainCourseStats]:
    """Build sorted list of individual observed train courses for the operating date."""
    latest, counts = _collapse_courses(rows)
    items: list[tuple[int, int, str, TrainCourseStats]] = []

    for key, course in latest.items():
        is_cancelled = course.status == _CANCELLED
        delay = None if is_cancelled else max(0, course.delay_minutes)
        is_delayed = (not is_cancelled) and (delay is not None and delay > threshold)
        severity = 3 if is_cancelled else (2 if is_delayed else 1)
        course_id = f"{course.route_key}:{course.schedule_id or '0'}:{course.order_id or '0'}"
        items.append(
            (
                severity,
                delay if delay is not None else -1,
                course.train_number,
                TrainCourseStats(
                    course_id=course_id,
                    route_key=course.route_key,
                    station_name=course.station_name,
                    train_number=course.train_number,
                    train_name=course.train_name,
                    carrier_code=course.carrier_code,
                    status=course.status,
                    delay_minutes=delay,
                    is_delayed=is_delayed,
                    is_cancelled=is_cancelled,
                    snapshots_count=counts[key],
                    last_recorded_at=course.recorded_at,
                ),
            )
        )

    items.sort(key=lambda entry: (-entry[0], -entry[1], entry[2], entry[3].station_name))
    selected = items if max_items is None else items[:max_items]
    return [entry[3] for entry in selected]


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name});").fetchall()
    return {str(r[1]) for r in rows}


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?;",
        (table_name,),
    ).fetchone()
    return row is not None


def _fetch_snapshot_rows(
    conn: sqlite3.Connection, start_date: str, end_date: str
) -> list[_SnapshotRow]:
    cols = _table_columns(conn, "delay_snapshots")
    has_rich_cols = {"train_number", "train_name", "carrier_code"}.issubset(cols)
    query = (
        """
        SELECT ds.id, tr.route_key, tr.station_name, ds.operating_date,
               ds.schedule_id, ds.order_id,
               COALESCE(NULLIF(ds.train_number, ''), tr.train_number) AS train_number,
               ds.train_name AS train_name,
               COALESCE(ds.carrier_code, tr.carrier_code) AS carrier_code,
               ds.train_status, ds.effective_delay_minutes, ds.recorded_at
        FROM delay_snapshots ds
        JOIN tracked_routes tr ON tr.id = ds.route_id
        WHERE ds.operating_date BETWEEN ? AND ?
        ORDER BY ds.operating_date ASC, ds.recorded_at ASC, ds.id ASC;
        """
        if has_rich_cols
        else """
        SELECT ds.id, tr.route_key, tr.station_name, ds.operating_date,
               ds.schedule_id, ds.order_id,
               tr.train_number AS train_number,
               NULL AS train_name,
               tr.carrier_code AS carrier_code,
               ds.train_status, ds.effective_delay_minutes, ds.recorded_at
        FROM delay_snapshots ds
        JOIN tracked_routes tr ON tr.id = ds.route_id
        WHERE ds.operating_date BETWEEN ? AND ?
        ORDER BY ds.operating_date ASC, ds.recorded_at ASC, ds.id ASC;
        """
    )
    cursor = conn.execute(query, (start_date, end_date))
    return [
        _SnapshotRow(
            row_id=int(r[0]),
            route_key=str(r[1]),
            station_name=str(r[2]),
            operating_date=str(r[3]),
            schedule_id=str(r[4]) if r[4] is not None else "",
            order_id=str(r[5]) if r[5] is not None else "",
            train_number=str(r[6]) if r[6] is not None else "",
            train_name=str(r[7]) if r[7] is not None else None,
            carrier_code=str(r[8]) if r[8] is not None else None,
            status=str(r[9]),
            delay_minutes=int(r[10]),
            recorded_at=str(r[11]),
        )
        for r in cursor.fetchall()
    ]


def _fetch_active_routes(conn: sqlite3.Connection) -> list[tuple[str, str, str | None, str, str]]:
    cursor = conn.execute(
        """
        SELECT route_key, train_number, carrier_code, station_id, station_name
        FROM tracked_routes
        WHERE is_active = 1
        ORDER BY id ASC;
        """
    )
    return [
        (str(r[0]), str(r[1]), (str(r[2]) if r[2] is not None else None), str(r[3]), str(r[4]))
        for r in cursor.fetchall()
    ]


def _fetch_network_stats(
    conn: sqlite3.Connection,
    operating_date: str,
) -> NetworkStatsExport | None:
    if not _table_exists(conn, "daily_network_stats"):
        return None
    row = conn.execute(
        """
        SELECT operating_date, total_trains, not_started_count, in_progress_count,
               completed_count, cancelled_count, partial_cancelled_count, updated_at
        FROM daily_network_stats
        WHERE operating_date = ?;
        """,
        (operating_date,),
    ).fetchone()
    if row is None:
        return None
    return NetworkStatsExport(
        operating_date=str(row[0]),
        total_trains=int(row[1]),
        not_started_count=int(row[2]) if row[2] is not None else None,
        in_progress_count=int(row[3]) if row[3] is not None else None,
        completed_count=int(row[4]) if row[4] is not None else None,
        cancelled_count=int(row[5]),
        partial_cancelled_count=int(row[6]) if row[6] is not None else None,
        updated_at=str(row[7]) if row[7] is not None else None,
    )


def build_site_stats(
    conn: sqlite3.Connection,
    *,
    demo_mode: bool,
    operating_date: date,
    now_utc: datetime | None = None,
    on_time_threshold_minutes: int = 5,
    history_days: int = DEFAULT_HISTORY_DAYS,
) -> SiteStats:
    """Build the web statistics document from an open SQLite connection (no network, no writes)."""
    if not MIN_HISTORY_DAYS <= history_days <= MAX_HISTORY_DAYS:
        raise ValueError(f"history_days must be between {MIN_HISTORY_DAYS} and {MAX_HISTORY_DAYS}")
    generated = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)

    start = operating_date - timedelta(days=history_days - 1)
    active_routes = _fetch_active_routes(conn)
    active_route_keys = {route[0] for route in active_routes}
    stations = {route[3] for route in active_routes}

    rows = [
        r
        for r in _fetch_snapshot_rows(conn, start.isoformat(), operating_date.isoformat())
        if r.route_key in active_route_keys
    ]
    day_str = operating_date.isoformat()
    today_rows = [r for r in rows if r.operating_date == day_str]

    rows_by_route: dict[str, list[_SnapshotRow]] = {}
    for row in today_rows:
        rows_by_route.setdefault(row.route_key, []).append(row)

    routes: list[RouteStats] = []
    for route_key, train_number, carrier_code, _station_id, station_name in active_routes:
        route_rows = rows_by_route.get(route_key, [])
        newest = max(route_rows, key=lambda r: r.recency) if route_rows else None
        agg = _aggregate(route_rows, on_time_threshold_minutes)
        latest_courses, _ = _collapse_courses(route_rows)
        carriers = sorted({c.carrier_code for c in latest_courses.values() if c.carrier_code})
        sample_trains = sorted({c.train_number for c in latest_courses.values() if c.train_number})[
            :8
        ]
        routes.append(
            RouteStats(
                **agg.model_dump(),
                route_key=route_key,
                train_number=train_number,
                carrier_code=carrier_code,
                station_name=station_name,
                latest_status=newest.status if newest else None,
                last_recorded_at=newest.recorded_at if newest else None,
                carriers=carriers,
                sample_trains=sample_trains,
            )
        )

    trains = _build_train_courses(today_rows, on_time_threshold_minutes)
    network_stats = _fetch_network_stats(conn, day_str)

    rows_by_day: dict[str, list[_SnapshotRow]] = {}
    for row in rows:
        rows_by_day.setdefault(row.operating_date, []).append(row)
    history = [
        HistoryDay(date=day, **_aggregate(day_rows, on_time_threshold_minutes).model_dump())
        for day, day_rows in sorted(rows_by_day.items())
    ]

    methodology = Methodology(
        on_time_threshold_minutes=on_time_threshold_minutes,
        monitored_stations=len(stations),
        monitored_routes=len(active_routes),
        monitored_scope=MONITORED_SCOPE_DESCRIPTION,
        counting_unit="unikalny kurs pociągu w danym dniu operacyjnym",
        course_key=["route_key", "operating_date", "schedule_id", "order_id"],
        delay_basis="ostatni zapis kursu danego dnia; wcześniejsze przyjazdy liczone jako 0 min",
        history_window_days=history_days,
        notes=[
            f"Kurs punktualny: opóźnienie <= {on_time_threshold_minutes} min. "
            "Kurs odwołany liczy się do mianownika punktualności.",
            "Każdy kurs (schedule_id + order_id) na monitorowanej stacji zapisywany jest osobno "
            "— pociągi nie nadpisują się w ramach jednej wersji danych.",
            "Każdy kurs liczymy raz dziennie (ostatni zapis); "
            "powtórzone zapisy tego samego kursu nie zawyżają liczb.",
            "Średnie i maksymalne opóźnienie dotyczą kursów nieodwołanych.",
            "Statystyki punktualności obejmują monitorowane stacje (wszyscy przewoźnicy), "
            "a osobna sekcja krajowa pochodzi z /api/v1/operations/statistics dla całej sieci.",
            "Historia zawiera tylko dni, dla których baza ma zapisy.",
        ],
    )
    return SiteStats(
        schema_version=SCHEMA_VERSION,
        demo_mode=demo_mode,
        generated_at_utc=generated.strftime("%Y-%m-%dT%H:%M:%SZ"),
        operating_date=day_str,
        methodology=methodology,
        network_stats=network_stats,
        summary=_aggregate(today_rows, on_time_threshold_minutes),
        routes=routes,
        trains=trains,
        history=history,
    )


def _sqlite_file_from_url(database_url: str) -> Path:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix) or database_url == "sqlite:///:memory:":
        raise SiteExportError("Site export needs a file-based SQLite DATABASE_URL (sqlite:///...)")
    path = Path(database_url[len(prefix) :])
    if not path.is_file():
        raise SiteExportError(f"SQLite database file not found: {path}")
    return path


def _open_read_only(db_file: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON;")
    return conn


def _write_json_atomic(output_path: Path, payload: dict[str, Any]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(output_path.name + ".tmp")
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    tmp_path.write_bytes(text.encode("utf-8"))
    os.replace(tmp_path, output_path)


def export_site_stats(
    settings: Settings,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    *,
    operating_date: date | None = None,
    now_utc: datetime | None = None,
    history_days: int = DEFAULT_HISTORY_DAYS,
) -> Path:
    """Export site stats JSON from the local SQLite DB only (0 PKP PLK API requests)."""
    current = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    target_date = operating_date or current.astimezone(ZoneInfo(settings.TIMEZONE)).date()
    db_file = _sqlite_file_from_url(settings.DATABASE_URL)
    try:
        conn = _open_read_only(db_file)
        try:
            stats = build_site_stats(
                conn,
                demo_mode=settings.DEMO_MODE,
                operating_date=target_date,
                now_utc=current,
                on_time_threshold_minutes=settings.DAILY_ON_TIME_THRESHOLD_MINUTES,
                history_days=history_days,
            )
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise SiteExportError(f"Cannot read SQLite database {db_file}: {exc}") from exc

    _write_json_atomic(output_path, stats.model_dump(mode="json"))
    return output_path


def main(argv: Sequence[str] | None = None) -> int:
    """CLI: python -m plk_monitor.site_export [--demo] [--output site_dist/stats.json]."""
    parser = argparse.ArgumentParser(
        prog="plk-site-export",
        description="Export local SQLite statistics to site_dist/stats.json (no API calls).",
    )
    parser.add_argument("--demo", action="store_true", help="Mark the export as demo_mode=true.")
    parser.add_argument("--config", type=Path, default=None, help="Path to config.yaml.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH, help="Output JSON.")
    parser.add_argument("--date", type=date.fromisoformat, default=None, help="YYYY-MM-DD.")
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_HISTORY_DAYS,
        help=f"History window in days ({MIN_HISTORY_DAYS}-{MAX_HISTORY_DAYS}).",
    )
    args = parser.parse_args(argv)

    overrides: dict[str, Any] = {}
    if args.demo:
        overrides["DEMO_MODE"] = True
    if args.config is not None:
        overrides["CONFIG_FILE"] = args.config
    try:
        settings = load_settings(cli_overrides=overrides)
        written = export_site_stats(
            settings,
            args.output,
            operating_date=args.date,
            history_days=args.days,
        )
    except (ValidationError, ValueError, SiteExportError) as exc:
        print(f"Site export failed: {exc}", file=sys.stderr)
        return 1
    print(f"Wrote {written} (demo_mode={settings.DEMO_MODE}, source=local SQLite, API calls=0)")
    return 0


__all__ = [
    "MONITORED_SCOPE_DESCRIPTION",
    "NetworkStatsExport",
    "SiteExportError",
    "SiteStats",
    "TrainCourseStats",
    "build_site_stats",
    "export_site_stats",
    "main",
]


if __name__ == "__main__":
    sys.exit(main())
