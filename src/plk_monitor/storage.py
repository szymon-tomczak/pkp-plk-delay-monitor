"""SQLite WAL repository and PostgreSQL-ready StorageProtocol."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Protocol

from plk_monitor.config import TrackedRouteConfig
from plk_monitor.models import (
    AlertEvent,
    AlertType,
    DailyNetworkStats,
    ScheduleTrainMeta,
    TrainSnapshot,
    TrainStatus,
)

_STARTUP_PRAGMAS = (
    "PRAGMA journal_mode = WAL;",
    "PRAGMA busy_timeout = 5000;",
    "PRAGMA foreign_keys = ON;",
    "PRAGMA temp_store = MEMORY;",
)

_DELAY_SNAPSHOTS_DDL = """
CREATE TABLE IF NOT EXISTS delay_snapshots (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id                  INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
    operating_date            TEXT NOT NULL,
    schedule_id               TEXT NOT NULL DEFAULT '',
    order_id                  TEXT NOT NULL DEFAULT '',
    train_number              TEXT NOT NULL DEFAULT '',
    train_name                TEXT,
    carrier_code              TEXT,
    data_version              TEXT NOT NULL,
    train_status              TEXT NOT NULL CHECK (
        train_status IN ('Scheduled', 'Running', 'Completed', 'Cancelled')
    ),
    planned_arrival           TEXT,
    actual_arrival            TEXT,
    arrival_delay_minutes     INTEGER NOT NULL DEFAULT 0 CHECK (arrival_delay_minutes >= -120),
    planned_departure         TEXT,
    actual_departure          TEXT,
    departure_delay_minutes   INTEGER NOT NULL DEFAULT 0 CHECK (departure_delay_minutes >= -120),
    effective_delay_minutes   INTEGER NOT NULL,
    recorded_at               TEXT NOT NULL,
    UNIQUE (route_id, operating_date, data_version, schedule_id, order_id)
);
"""

_SCHEMA_DDL = (
    """
CREATE TABLE IF NOT EXISTS tracked_routes (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    route_key       TEXT NOT NULL UNIQUE,
    train_number    TEXT NOT NULL,
    carrier_code    TEXT,
    station_id      TEXT NOT NULL,
    station_name    TEXT NOT NULL,
    schedule_id     TEXT,
    order_id        TEXT,
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
"""
    + _DELAY_SNAPSHOTS_DDL
    + """
CREATE INDEX IF NOT EXISTS idx_delay_snapshots_date_route
    ON delay_snapshots (operating_date, route_id, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_delay_snapshots_recorded_at
    ON delay_snapshots (recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_delay_snapshots_date_course
    ON delay_snapshots (operating_date, route_id, schedule_id, order_id);

CREATE TABLE IF NOT EXISTS schedule_metadata (
    schedule_id         TEXT NOT NULL,
    order_id            TEXT NOT NULL,
    train_number        TEXT NOT NULL,
    train_name          TEXT,
    carrier_code        TEXT,
    commercial_category TEXT,
    origin_station      TEXT,
    destination_station TEXT,
    updated_at          TEXT NOT NULL,
    PRIMARY KEY (schedule_id, order_id)
);

CREATE TABLE IF NOT EXISTS daily_network_stats (
    operating_date          TEXT PRIMARY KEY,
    total_trains            INTEGER NOT NULL CHECK (total_trains >= 0),
    on_time_count           INTEGER NOT NULL DEFAULT 0 CHECK (on_time_count >= 0),
    delayed_count           INTEGER NOT NULL DEFAULT 0 CHECK (delayed_count >= 0),
    cancelled_count         INTEGER NOT NULL DEFAULT 0 CHECK (cancelled_count >= 0),
    not_started_count       INTEGER,
    in_progress_count       INTEGER,
    completed_count         INTEGER,
    partial_cancelled_count INTEGER,
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sent_alerts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id                INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
    operating_date          TEXT NOT NULL,
    course_key              TEXT NOT NULL DEFAULT '',
    alert_type              TEXT NOT NULL CHECK (alert_type IN ('delay', 'cancellation')),
    dedup_key               TEXT NOT NULL UNIQUE,
    threshold_minutes       INTEGER NOT NULL,
    observed_delay_minutes  INTEGER NOT NULL,
    channel                 TEXT NOT NULL CHECK (channel IN ('console', 'webhook')),
    delivery_status         TEXT NOT NULL CHECK (delivery_status IN ('sent', 'failed')),
    cooldown_until          TEXT NOT NULL,
    sent_at                 TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sent_alerts_cooldown
    ON sent_alerts (route_id, operating_date, alert_type, cooldown_until DESC);

CREATE TABLE IF NOT EXISTS quota_ledger (
    window_type             TEXT NOT NULL CHECK (window_type IN ('hour', 'day')),
    window_key              TEXT NOT NULL,
    requests_total          INTEGER NOT NULL DEFAULT 0 CHECK (requests_total >= 0),
    requests_version_check  INTEGER NOT NULL DEFAULT 0 CHECK (requests_version_check >= 0),
    requests_delta_fetch    INTEGER NOT NULL DEFAULT 0 CHECK (requests_delta_fetch >= 0),
    requests_retry          INTEGER NOT NULL DEFAULT 0 CHECK (requests_retry >= 0),
    requests_failed         INTEGER NOT NULL DEFAULT 0 CHECK (requests_failed >= 0),
    updated_at              TEXT NOT NULL,
    PRIMARY KEY (window_type, window_key)
);

CREATE TABLE IF NOT EXISTS poller_state (
    state_key   TEXT PRIMARY KEY,
    state_value TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""
)


def utc_now_iso() -> str:
    """Format current UTC timestamp as ISO-8601 string."""
    return datetime.now(tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sqlite_path_from_url(database_url: str) -> str:
    if database_url == "sqlite:///:memory:":
        return ":memory:"
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        raise ValueError(f"Unsupported SQLite DATABASE_URL: {database_url}")
    raw_path = database_url[len(prefix) :]
    path = Path(raw_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


class StorageProtocol(Protocol):
    """Storage abstraction supporting SQLite MVP and future PostgreSQL adapter."""

    def initialize(self) -> None: ...
    def sync_tracked_routes(self, routes: list[TrackedRouteConfig]) -> None: ...
    def upsert_snapshot(self, snapshot: TrainSnapshot) -> None: ...
    def get_latest_snapshots(
        self,
        route_key: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TrainSnapshot]: ...
    def get_snapshots_for_date(self, operating_date: str) -> list[TrainSnapshot]: ...
    def upsert_schedule_metadata(self, items: Sequence[ScheduleTrainMeta]) -> None: ...
    def get_schedule_metadata_map(self) -> dict[tuple[str, str], ScheduleTrainMeta]: ...
    def upsert_network_stats(self, stats: DailyNetworkStats) -> None: ...
    def get_network_stats(self, operating_date: str) -> DailyNetworkStats | None: ...
    def has_active_alert_cooldown(
        self,
        route_key: str,
        operating_date: str,
        alert_type: AlertType,
        now_utc_iso: str,
        *,
        course_key: str = "",
    ) -> bool: ...
    def record_sent_alert(
        self,
        event: AlertEvent,
        channel: str,
        delivery_status: str,
    ) -> None: ...
    def prune_old_records(
        self,
        keep_days: int = 30,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, int]: ...
    def get_poller_state(self, state_key: str) -> str | None: ...
    def set_poller_state(self, state_key: str, state_value: str) -> None: ...
    def delete_poller_state(self, state_key: str) -> None: ...
    def health_check(self) -> bool: ...
    def close(self) -> None: ...


class SqliteStorage:
    """SQLite WAL storage implementation with explicit BEGIN IMMEDIATE transactions."""

    def __init__(self, database_url: str) -> None:
        self._db_path = _sqlite_path_from_url(database_url)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self._db_path,
            isolation_level=None,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        for pragma in _STARTUP_PRAGMAS:
            self._conn.execute(pragma)

    @property
    def connection(self) -> sqlite3.Connection:
        """Expose underlying sqlite3 connection for atomic quota transactions."""
        return self._conn

    def initialize(self) -> None:
        """Create schema tables and indexes idempotently, migrating legacy tables."""
        with self._lock:
            self._conn.executescript(_SCHEMA_DDL)
            self._migrate_delay_snapshots_if_needed()
            self._migrate_sent_alerts_if_needed()
            self._migrate_schedule_metadata_if_needed()

    def _migrate_schedule_metadata_if_needed(self) -> None:
        """Add origin_station and destination_station columns to legacy schedule_metadata tables."""
        cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(schedule_metadata);").fetchall()
        }
        if "origin_station" not in cols:
            self._conn.execute("ALTER TABLE schedule_metadata ADD COLUMN origin_station TEXT;")
        if "destination_station" not in cols:
            self._conn.execute("ALTER TABLE schedule_metadata ADD COLUMN destination_station TEXT;")

    def _migrate_sent_alerts_if_needed(self) -> None:
        """Add course_key column and index to legacy sent_alerts tables without losing rows."""
        cols = {
            str(r["name"]) for r in self._conn.execute("PRAGMA table_info(sent_alerts);").fetchall()
        }
        if "course_key" not in cols:
            self._conn.execute(
                "ALTER TABLE sent_alerts ADD COLUMN course_key TEXT NOT NULL DEFAULT '';"
            )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_sent_alerts_course_cooldown
                ON sent_alerts (
                    route_id, operating_date, course_key, alert_type, cooldown_until DESC
                );
            """
        )

    def _migrate_delay_snapshots_if_needed(self) -> None:
        """Upgrade legacy delay_snapshots table to include (schedule_id, order_id) uniqueness
        and per-snapshot train metadata columns without losing existing rows.
        """
        ddl_row = self._conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'delay_snapshots';"
        ).fetchone()
        if ddl_row is None or ddl_row["sql"] is None:
            return
        ddl = str(ddl_row["sql"])
        cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(delay_snapshots);").fetchall()
        }
        has_new_unique = "UNIQUE (route_id, operating_date, data_version, schedule_id, order_id)"
        has_new_cols = {"train_number", "train_name", "carrier_code"}.issubset(cols)
        if has_new_unique in ddl and has_new_cols:
            return

        copy_sql = (
            """
            INSERT OR REPLACE INTO delay_snapshots_new (
                id, route_id, operating_date, schedule_id, order_id,
                train_number, train_name, carrier_code, data_version,
                train_status, planned_arrival, actual_arrival, arrival_delay_minutes,
                planned_departure, actual_departure, departure_delay_minutes,
                effective_delay_minutes, recorded_at
            )
            SELECT
                ds.id,
                ds.route_id,
                ds.operating_date,
                COALESCE(ds.schedule_id, ''),
                COALESCE(ds.order_id, ''),
                COALESCE(NULLIF(ds.train_number, ''), tr.train_number, ''),
                ds.train_name,
                COALESCE(ds.carrier_code, tr.carrier_code),
                ds.data_version,
                ds.train_status,
                ds.planned_arrival,
                ds.actual_arrival,
                ds.arrival_delay_minutes,
                ds.planned_departure,
                ds.actual_departure,
                ds.departure_delay_minutes,
                ds.effective_delay_minutes,
                ds.recorded_at
            FROM delay_snapshots ds
            LEFT JOIN tracked_routes tr ON tr.id = ds.route_id;
            """
            if has_new_cols
            else """
            INSERT OR REPLACE INTO delay_snapshots_new (
                id, route_id, operating_date, schedule_id, order_id,
                train_number, train_name, carrier_code, data_version,
                train_status, planned_arrival, actual_arrival, arrival_delay_minutes,
                planned_departure, actual_departure, departure_delay_minutes,
                effective_delay_minutes, recorded_at
            )
            SELECT
                ds.id,
                ds.route_id,
                ds.operating_date,
                COALESCE(ds.schedule_id, ''),
                COALESCE(ds.order_id, ''),
                COALESCE(tr.train_number, ''),
                NULL,
                tr.carrier_code,
                ds.data_version,
                ds.train_status,
                ds.planned_arrival,
                ds.actual_arrival,
                ds.arrival_delay_minutes,
                ds.planned_departure,
                ds.actual_departure,
                ds.departure_delay_minutes,
                ds.effective_delay_minutes,
                ds.recorded_at
            FROM delay_snapshots ds
            LEFT JOIN tracked_routes tr ON tr.id = ds.route_id;
            """
        )

        self._conn.execute("PRAGMA foreign_keys = OFF;")
        try:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                self._conn.execute("DROP TABLE IF EXISTS delay_snapshots_new;")
                self._conn.execute(
                    _DELAY_SNAPSHOTS_DDL.replace(
                        "CREATE TABLE IF NOT EXISTS delay_snapshots",
                        "CREATE TABLE delay_snapshots_new",
                        1,
                    )
                )
                self._conn.execute(copy_sql)
                self._conn.execute("DROP TABLE delay_snapshots;")
                self._conn.execute("ALTER TABLE delay_snapshots_new RENAME TO delay_snapshots;")
                self._conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_delay_snapshots_date_route
                        ON delay_snapshots (operating_date, route_id, recorded_at DESC);
                    """
                )
                self._conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_delay_snapshots_recorded_at
                        ON delay_snapshots (recorded_at DESC);
                    """
                )
                self._conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_delay_snapshots_date_course
                        ON delay_snapshots (operating_date, route_id, schedule_id, order_id);
                    """
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
        finally:
            self._conn.execute("PRAGMA foreign_keys = ON;")

    def sync_tracked_routes(self, routes: list[TrackedRouteConfig]) -> None:
        """Idempotently upsert tracked_routes from config.yaml and deactivate removed ones."""
        now = utc_now_iso()
        active_set = {route.route_id for route in routes}
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                for route in routes:
                    self._conn.execute(
                        """
                        INSERT INTO tracked_routes (
                            route_key, train_number, carrier_code, station_id, station_name,
                            schedule_id, order_id, is_active, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                        ON CONFLICT (route_key) DO UPDATE SET
                            train_number = excluded.train_number,
                            carrier_code = excluded.carrier_code,
                            station_id = excluded.station_id,
                            station_name = excluded.station_name,
                            schedule_id = excluded.schedule_id,
                            order_id = excluded.order_id,
                            is_active = 1,
                            updated_at = excluded.updated_at;
                        """,
                        (
                            route.route_id,
                            route.train_number,
                            route.carrier_code,
                            route.station_id,
                            route.station_name,
                            route.schedule_id,
                            route.order_id,
                            now,
                            now,
                        ),
                    )
                existing_active = [
                    str(row["route_key"])
                    for row in self._conn.execute(
                        "SELECT route_key FROM tracked_routes WHERE is_active = 1;"
                    ).fetchall()
                ]
                for stale_key in existing_active:
                    if stale_key not in active_set:
                        self._conn.execute(
                            """
                            UPDATE tracked_routes
                            SET is_active = 0, updated_at = ?
                            WHERE route_key = ?;
                            """,
                            (now, stale_key),
                        )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def _get_route_db_id(self, route_key: str) -> int:
        row = self._conn.execute(
            "SELECT id FROM tracked_routes WHERE route_key = ?;",
            (route_key,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown tracked route_key: {route_key}")
        return int(row["id"])

    def upsert_snapshot(self, snapshot: TrainSnapshot) -> None:
        """Insert or update a delay snapshot for
        (route_id, operating_date, data_version, schedule_id, order_id).
        """
        schedule_id = snapshot.schedule_id or ""
        order_id = snapshot.order_id or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                route_db_id = self._get_route_db_id(snapshot.route_key)
                self._conn.execute(
                    """
                    INSERT INTO delay_snapshots (
                        route_id, operating_date, schedule_id, order_id,
                        train_number, train_name, carrier_code, data_version,
                        train_status, planned_arrival, actual_arrival, arrival_delay_minutes,
                        planned_departure, actual_departure, departure_delay_minutes,
                        effective_delay_minutes, recorded_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (route_id, operating_date, data_version, schedule_id, order_id)
                    DO UPDATE SET
                        train_number = excluded.train_number,
                        train_name = excluded.train_name,
                        carrier_code = excluded.carrier_code,
                        train_status = excluded.train_status,
                        planned_arrival = COALESCE(
                            excluded.planned_arrival, delay_snapshots.planned_arrival
                        ),
                        actual_arrival = COALESCE(
                            excluded.actual_arrival, delay_snapshots.actual_arrival
                        ),
                        arrival_delay_minutes = excluded.arrival_delay_minutes,
                        planned_departure = COALESCE(
                            excluded.planned_departure, delay_snapshots.planned_departure
                        ),
                        actual_departure = COALESCE(
                            excluded.actual_departure, delay_snapshots.actual_departure
                        ),
                        departure_delay_minutes = excluded.departure_delay_minutes,
                        effective_delay_minutes = excluded.effective_delay_minutes,
                        recorded_at = excluded.recorded_at;
                    """,
                    (
                        route_db_id,
                        snapshot.operating_date,
                        schedule_id,
                        order_id,
                        snapshot.train_number,
                        snapshot.train_name,
                        snapshot.carrier_code,
                        snapshot.data_version,
                        snapshot.train_status.value,
                        snapshot.planned_arrival,
                        snapshot.actual_arrival,
                        snapshot.arrival_delay_minutes,
                        snapshot.planned_departure,
                        snapshot.actual_departure,
                        snapshot.departure_delay_minutes,
                        snapshot.effective_delay_minutes,
                        snapshot.recorded_at,
                    ),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def get_latest_snapshots(
        self,
        route_key: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[TrainSnapshot]:
        """Fetch latest delay snapshots ordered by recency."""
        if route_key is not None:
            rows = self._conn.execute(
                """
                SELECT
                    tr.route_key,
                    COALESCE(NULLIF(ds.train_number, ''), tr.train_number) AS train_number,
                    ds.train_name,
                    COALESCE(ds.carrier_code, tr.carrier_code) AS carrier_code,
                    tr.station_id, tr.station_name,
                    ds.operating_date, ds.schedule_id, ds.order_id, ds.data_version,
                    ds.train_status, ds.planned_arrival, ds.actual_arrival,
                    ds.arrival_delay_minutes, ds.planned_departure, ds.actual_departure,
                    ds.departure_delay_minutes, ds.effective_delay_minutes, ds.recorded_at
                FROM delay_snapshots ds
                JOIN tracked_routes tr ON tr.id = ds.route_id
                WHERE tr.route_key = ?
                ORDER BY ds.recorded_at DESC, ds.id DESC
                LIMIT ? OFFSET ?;
                """,
                (route_key, limit, offset),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT
                    tr.route_key,
                    COALESCE(NULLIF(ds.train_number, ''), tr.train_number) AS train_number,
                    ds.train_name,
                    COALESCE(ds.carrier_code, tr.carrier_code) AS carrier_code,
                    tr.station_id, tr.station_name,
                    ds.operating_date, ds.schedule_id, ds.order_id, ds.data_version,
                    ds.train_status, ds.planned_arrival, ds.actual_arrival,
                    ds.arrival_delay_minutes, ds.planned_departure, ds.actual_departure,
                    ds.departure_delay_minutes, ds.effective_delay_minutes, ds.recorded_at
                FROM delay_snapshots ds
                JOIN tracked_routes tr ON tr.id = ds.route_id
                ORDER BY ds.recorded_at DESC, ds.id DESC
                LIMIT ? OFFSET ?;
                """,
                (limit, offset),
            ).fetchall()
        return [self._row_to_snapshot(row) for row in rows]

    def get_snapshots_for_date(self, operating_date: str) -> list[TrainSnapshot]:
        """Fetch all delay snapshots for a given Europe/Warsaw operating_date."""
        rows = self._conn.execute(
            """
            SELECT
                tr.route_key,
                COALESCE(NULLIF(ds.train_number, ''), tr.train_number) AS train_number,
                ds.train_name,
                COALESCE(ds.carrier_code, tr.carrier_code) AS carrier_code,
                tr.station_id, tr.station_name,
                ds.operating_date, ds.schedule_id, ds.order_id, ds.data_version,
                ds.train_status, ds.planned_arrival, ds.actual_arrival,
                ds.arrival_delay_minutes, ds.planned_departure, ds.actual_departure,
                ds.departure_delay_minutes, ds.effective_delay_minutes, ds.recorded_at
            FROM delay_snapshots ds
            JOIN tracked_routes tr ON tr.id = ds.route_id
            WHERE ds.operating_date = ?
            ORDER BY ds.recorded_at ASC, ds.id ASC;
            """,
            (operating_date,),
        ).fetchall()
        return [self._row_to_snapshot(row) for row in rows]

    @staticmethod
    def _row_to_snapshot(row: sqlite3.Row) -> TrainSnapshot:
        raw_sid = row["schedule_id"]
        raw_oid = row["order_id"]
        return TrainSnapshot(
            route_key=str(row["route_key"]),
            train_number=str(row["train_number"]),
            train_name=str(row["train_name"]) if row["train_name"] is not None else None,
            carrier_code=str(row["carrier_code"]) if row["carrier_code"] is not None else None,
            station_id=str(row["station_id"]),
            station_name=str(row["station_name"]),
            operating_date=str(row["operating_date"]),
            schedule_id=str(raw_sid) if raw_sid not in (None, "") else None,
            order_id=str(raw_oid) if raw_oid not in (None, "") else None,
            data_version=str(row["data_version"]),
            train_status=TrainStatus(str(row["train_status"])),
            planned_arrival=row["planned_arrival"],
            actual_arrival=row["actual_arrival"],
            arrival_delay_minutes=int(row["arrival_delay_minutes"]),
            planned_departure=row["planned_departure"],
            actual_departure=row["actual_departure"],
            departure_delay_minutes=int(row["departure_delay_minutes"]),
            effective_delay_minutes=int(row["effective_delay_minutes"]),
            recorded_at=str(row["recorded_at"]),
        )

    def upsert_schedule_metadata(self, items: Sequence[ScheduleTrainMeta]) -> None:
        """Persist train numbers, names, and carrier codes from /api/v1/schedules."""
        if not items:
            return
        now = utc_now_iso()
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            self._conn.executemany(
                """
                INSERT INTO schedule_metadata (
                    schedule_id, order_id, train_number, train_name,
                    carrier_code, commercial_category,
                    origin_station, destination_station, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (schedule_id, order_id) DO UPDATE SET
                    train_number = excluded.train_number,
                    train_name = excluded.train_name,
                    carrier_code = excluded.carrier_code,
                    commercial_category = excluded.commercial_category,
                    origin_station = COALESCE(
                        excluded.origin_station, schedule_metadata.origin_station
                    ),
                    destination_station = COALESCE(
                        excluded.destination_station, schedule_metadata.destination_station
                    ),
                    updated_at = excluded.updated_at;
                """,
                [
                    (
                        item.schedule_id,
                        item.order_id,
                        item.train_number,
                        item.train_name,
                        item.carrier_code,
                        item.commercial_category,
                        item.origin_station,
                        item.destination_station,
                        now,
                    )
                    for item in items
                ],
            )
            self._conn.execute("COMMIT;")
        except Exception:
            self._conn.execute("ROLLBACK;")
            raise

    def get_schedule_metadata_map(self) -> dict[tuple[str, str], ScheduleTrainMeta]:
        """Load cached schedule_metadata indexed by (schedule_id, order_id)."""
        rows = self._conn.execute(
            """
            SELECT schedule_id, order_id, train_number, train_name,
                   carrier_code, commercial_category,
                   origin_station, destination_station
            FROM schedule_metadata;
            """
        ).fetchall()
        result: dict[tuple[str, str], ScheduleTrainMeta] = {}
        for row in rows:
            sid = str(row["schedule_id"])
            oid = str(row["order_id"])
            result[(sid, oid)] = ScheduleTrainMeta(
                schedule_id=sid,
                order_id=oid,
                train_number=str(row["train_number"]),
                train_name=str(row["train_name"]) if row["train_name"] is not None else None,
                carrier_code=str(row["carrier_code"]) if row["carrier_code"] is not None else None,
                commercial_category=(
                    str(row["commercial_category"])
                    if row["commercial_category"] is not None
                    else None
                ),
                origin_station=(
                    str(row["origin_station"]) if row["origin_station"] is not None else None
                ),
                destination_station=(
                    str(row["destination_station"])
                    if row["destination_station"] is not None
                    else None
                ),
            )
        return result

    def upsert_network_stats(self, stats: DailyNetworkStats) -> None:
        """Persist daily nationwide statistics from /api/v1/operations/statistics."""
        now = utc_now_iso()
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            self._conn.execute(
                """
                INSERT INTO daily_network_stats (
                    operating_date, total_trains, on_time_count, delayed_count,
                    cancelled_count, not_started_count, in_progress_count,
                    completed_count, partial_cancelled_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (operating_date) DO UPDATE SET
                    total_trains = excluded.total_trains,
                    on_time_count = excluded.on_time_count,
                    delayed_count = excluded.delayed_count,
                    cancelled_count = excluded.cancelled_count,
                    not_started_count = excluded.not_started_count,
                    in_progress_count = excluded.in_progress_count,
                    completed_count = excluded.completed_count,
                    partial_cancelled_count = excluded.partial_cancelled_count,
                    updated_at = excluded.updated_at;
                """,
                (
                    stats.operating_date.isoformat(),
                    stats.total_trains,
                    stats.on_time_count,
                    stats.delayed_count,
                    stats.cancelled_count,
                    stats.not_started_count,
                    stats.in_progress_count,
                    stats.completed_count,
                    stats.partial_cancelled_count,
                    now,
                ),
            )
            self._conn.execute("COMMIT;")
        except Exception:
            self._conn.execute("ROLLBACK;")
            raise

    def get_network_stats(self, operating_date: str) -> DailyNetworkStats | None:
        """Read persisted nationwide daily statistics for operating_date."""
        row = self._conn.execute(
            """
            SELECT operating_date, total_trains, on_time_count, delayed_count,
                   cancelled_count, not_started_count, in_progress_count,
                   completed_count, partial_cancelled_count
            FROM daily_network_stats
            WHERE operating_date = ?;
            """,
            (operating_date,),
        ).fetchone()
        if row is None:
            return None
        return DailyNetworkStats(
            operating_date=date.fromisoformat(str(row["operating_date"])),
            total_trains=int(row["total_trains"]),
            on_time_count=int(row["on_time_count"]),
            delayed_count=int(row["delayed_count"]),
            cancelled_count=int(row["cancelled_count"]),
            not_started_count=(
                int(row["not_started_count"]) if row["not_started_count"] is not None else None
            ),
            in_progress_count=(
                int(row["in_progress_count"]) if row["in_progress_count"] is not None else None
            ),
            completed_count=(
                int(row["completed_count"]) if row["completed_count"] is not None else None
            ),
            partial_cancelled_count=(
                int(row["partial_cancelled_count"])
                if row["partial_cancelled_count"] is not None
                else None
            ),
        )

    def has_active_alert_cooldown(
        self,
        route_key: str,
        operating_date: str,
        alert_type: AlertType,
        now_utc_iso: str,
        *,
        course_key: str = "",
    ) -> bool:
        """Check if an active cooldown exists in sent_alerts for the course."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT 1
                FROM sent_alerts sa
                JOIN tracked_routes tr ON tr.id = sa.route_id
                WHERE tr.route_key = ?
                  AND sa.operating_date = ?
                  AND sa.course_key = ?
                  AND sa.alert_type = ?
                  AND sa.cooldown_until > ?
                LIMIT 1;
                """,
                (route_key, operating_date, course_key, alert_type.value, now_utc_iso),
            ).fetchone()
        return row is not None

    def record_sent_alert(
        self,
        event: AlertEvent,
        channel: str,
        delivery_status: str,
    ) -> None:
        """Persist a sent or failed alert delivery record."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                route_db_id = self._get_route_db_id(event.route_key)
                self._conn.execute(
                    """
                    INSERT INTO sent_alerts (
                        route_id, operating_date, course_key, alert_type, dedup_key,
                        threshold_minutes, observed_delay_minutes,
                        channel, delivery_status, cooldown_until, sent_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (dedup_key) DO NOTHING;
                    """,
                    (
                        route_db_id,
                        event.operating_date,
                        event.course_key,
                        event.alert_type.value,
                        event.dedup_key,
                        event.threshold_minutes,
                        event.observed_delay_minutes,
                        channel,
                        delivery_status,
                        event.cooldown_until,
                        event.sent_at,
                    ),
                )
                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise

    def prune_old_records(
        self,
        keep_days: int = 30,
        *,
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        """Delete operational rows older than ``keep_days`` to bound SQLite growth."""
        if keep_days < 1:
            raise ValueError("keep_days must be >= 1")
        ref = now_utc or datetime.now(tz=UTC)
        ref_utc = ref.replace(tzinfo=UTC) if ref.tzinfo is None else ref.astimezone(UTC)
        cutoff_date = (ref_utc.date() - timedelta(days=keep_days)).isoformat()
        cutoff_iso = (ref_utc - timedelta(days=keep_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

        deleted: dict[str, int] = {}
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE;")
            try:
                cur_snaps = self._conn.execute(
                    "DELETE FROM delay_snapshots WHERE operating_date < ?;",
                    (cutoff_date,),
                )
                deleted["delay_snapshots"] = max(0, cur_snaps.rowcount)

                cur_alerts = self._conn.execute(
                    "DELETE FROM sent_alerts WHERE operating_date < ?;",
                    (cutoff_date,),
                )
                deleted["sent_alerts"] = max(0, cur_alerts.rowcount)

                cur_net = self._conn.execute(
                    "DELETE FROM daily_network_stats WHERE operating_date < ?;",
                    (cutoff_date,),
                )
                deleted["daily_network_stats"] = max(0, cur_net.rowcount)

                cur_quota = self._conn.execute(
                    "DELETE FROM quota_ledger WHERE updated_at < ?;",
                    (cutoff_iso,),
                )
                deleted["quota_ledger"] = max(0, cur_quota.rowcount)

                self._conn.execute("COMMIT;")
            except Exception:
                self._conn.execute("ROLLBACK;")
                raise
        return deleted

    def get_poller_state(self, state_key: str) -> str | None:
        """Read persisted poller_state value."""
        row = self._conn.execute(
            "SELECT state_value FROM poller_state WHERE state_key = ?;",
            (state_key,),
        ).fetchone()
        return str(row["state_value"]) if row is not None else None

    def set_poller_state(self, state_key: str, state_value: str) -> None:
        """Upsert persisted poller_state key-value pair."""
        now = utc_now_iso()
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            self._conn.execute(
                """
                INSERT INTO poller_state (state_key, state_value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT (state_key) DO UPDATE SET
                    state_value = excluded.state_value,
                    updated_at = excluded.updated_at;
                """,
                (state_key, state_value, now),
            )
            self._conn.execute("COMMIT;")
        except Exception:
            self._conn.execute("ROLLBACK;")
            raise

    def delete_poller_state(self, state_key: str) -> None:
        """Delete a poller_state key (e.g. on HTTP 410 cursor reset)."""
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            self._conn.execute(
                "DELETE FROM poller_state WHERE state_key = ?;",
                (state_key,),
            )
            self._conn.execute("COMMIT;")
        except Exception:
            self._conn.execute("ROLLBACK;")
            raise

    def health_check(self) -> bool:
        """Run SELECT 1 to verify SQLite connectivity."""
        try:
            row = self._conn.execute("SELECT 1;").fetchone()
            return row is not None and int(row[0]) == 1
        except sqlite3.Error:
            return False

    def close(self) -> None:
        """Close the SQLite connection."""
        self._conn.close()
