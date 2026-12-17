"""SQLite WAL repository and PostgreSQL-ready StorageProtocol."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from plk_monitor.config import TrackedRouteConfig
from plk_monitor.models import AlertEvent, AlertType, TrainSnapshot, TrainStatus

_STARTUP_PRAGMAS = (
    "PRAGMA journal_mode = WAL;",
    "PRAGMA busy_timeout = 5000;",
    "PRAGMA foreign_keys = ON;",
    "PRAGMA temp_store = MEMORY;",
)

_SCHEMA_DDL = """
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

CREATE TABLE IF NOT EXISTS delay_snapshots (
    id                        INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id                  INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
    operating_date            TEXT NOT NULL,
    schedule_id               TEXT,
    order_id                  TEXT,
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
    UNIQUE (route_id, operating_date, data_version)
);

CREATE INDEX IF NOT EXISTS idx_delay_snapshots_date_route
    ON delay_snapshots (operating_date, route_id, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_delay_snapshots_recorded_at
    ON delay_snapshots (recorded_at DESC);

CREATE TABLE IF NOT EXISTS sent_alerts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id                INTEGER NOT NULL REFERENCES tracked_routes(id) ON DELETE CASCADE,
    operating_date          TEXT NOT NULL,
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
    def has_active_alert_cooldown(
        self,
        route_key: str,
        operating_date: str,
        alert_type: AlertType,
        now_utc_iso: str,
    ) -> bool: ...
    def record_sent_alert(
        self,
        event: AlertEvent,
        channel: str,
        delivery_status: str,
    ) -> None: ...
    def get_poller_state(self, state_key: str) -> str | None: ...
    def set_poller_state(self, state_key: str, state_value: str) -> None: ...
    def delete_poller_state(self, state_key: str) -> None: ...
    def health_check(self) -> bool: ...
    def close(self) -> None: ...


class SqliteStorage:
    """SQLite WAL storage implementation with explicit BEGIN IMMEDIATE transactions."""

    def __init__(self, database_url: str) -> None:
        self._db_path = _sqlite_path_from_url(database_url)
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
        """Create schema tables and indexes idempotently."""
        self._conn.executescript(_SCHEMA_DDL)

    def sync_tracked_routes(self, routes: list[TrackedRouteConfig]) -> None:
        """Idempotently upsert tracked_routes from config.yaml."""
        now = utc_now_iso()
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
        """Insert or update a delay snapshot for (route_id, operating_date, data_version)."""
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            route_db_id = self._get_route_db_id(snapshot.route_key)
            self._conn.execute(
                """
                INSERT INTO delay_snapshots (
                    route_id, operating_date, schedule_id, order_id, data_version,
                    train_status, planned_arrival, actual_arrival, arrival_delay_minutes,
                    planned_departure, actual_departure, departure_delay_minutes,
                    effective_delay_minutes, recorded_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (route_id, operating_date, data_version) DO UPDATE SET
                    train_status = excluded.train_status,
                    actual_arrival = excluded.actual_arrival,
                    arrival_delay_minutes = excluded.arrival_delay_minutes,
                    actual_departure = excluded.actual_departure,
                    departure_delay_minutes = excluded.departure_delay_minutes,
                    effective_delay_minutes = excluded.effective_delay_minutes,
                    recorded_at = excluded.recorded_at;
                """,
                (
                    route_db_id,
                    snapshot.operating_date,
                    snapshot.schedule_id,
                    snapshot.order_id,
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
        """Fetch latest delay snapshot per tracked route."""
        if route_key is not None:
            rows = self._conn.execute(
                """
                SELECT
                    tr.route_key, tr.train_number, tr.station_id, tr.station_name,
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
                    tr.route_key, tr.train_number, tr.station_id, tr.station_name,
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
                tr.route_key, tr.train_number, tr.station_id, tr.station_name,
                ds.operating_date, ds.schedule_id, ds.order_id, ds.data_version,
                ds.train_status, ds.planned_arrival, ds.actual_arrival,
                ds.arrival_delay_minutes, ds.planned_departure, ds.actual_departure,
                ds.departure_delay_minutes, ds.effective_delay_minutes, ds.recorded_at
            FROM delay_snapshots ds
            JOIN tracked_routes tr ON tr.id = ds.route_id
            WHERE ds.operating_date = ?
            ORDER BY ds.recorded_at ASC;
            """,
            (operating_date,),
        ).fetchall()
        return [self._row_to_snapshot(row) for row in rows]

    @staticmethod
    def _row_to_snapshot(row: sqlite3.Row) -> TrainSnapshot:
        return TrainSnapshot(
            route_key=str(row["route_key"]),
            train_number=str(row["train_number"]),
            station_id=str(row["station_id"]),
            station_name=str(row["station_name"]),
            operating_date=str(row["operating_date"]),
            schedule_id=row["schedule_id"],
            order_id=row["order_id"],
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

    def has_active_alert_cooldown(
        self,
        route_key: str,
        operating_date: str,
        alert_type: AlertType,
        now_utc_iso: str,
    ) -> bool:
        """Check if an active cooldown exists in sent_alerts."""
        row = self._conn.execute(
            """
            SELECT 1
            FROM sent_alerts sa
            JOIN tracked_routes tr ON tr.id = sa.route_id
            WHERE tr.route_key = ?
              AND sa.operating_date = ?
              AND sa.alert_type = ?
              AND sa.cooldown_until > ?
            LIMIT 1;
            """,
            (route_key, operating_date, alert_type.value, now_utc_iso),
        ).fetchone()
        return row is not None

    def record_sent_alert(
        self,
        event: AlertEvent,
        channel: str,
        delivery_status: str,
    ) -> None:
        """Persist a sent or failed alert delivery record."""
        self._conn.execute("BEGIN IMMEDIATE;")
        try:
            route_db_id = self._get_route_db_id(event.route_key)
            self._conn.execute(
                """
                INSERT INTO sent_alerts (
                    route_id, operating_date, alert_type, dedup_key,
                    threshold_minutes, observed_delay_minutes,
                    channel, delivery_status, cooldown_until, sent_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (dedup_key) DO NOTHING;
                """,
                (
                    route_db_id,
                    event.operating_date,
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
