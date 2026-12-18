"""Unit tests for AlertEngine threshold evaluation, cooldown deduplication, and restarts."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import SecretStr

from plk_monitor.alerts import AlertEngine
from plk_monitor.config import TrackedRouteConfig
from plk_monitor.logging_config import RedactingFilter
from plk_monitor.models import AlertType, TrainSnapshot, TrainStatus
from plk_monitor.storage import SqliteStorage


def _route_configs() -> list[TrackedRouteConfig]:
    return [
        TrackedRouteConfig(
            route_id="WAW-KRK-IC1300",
            train_number="IC 1300",
            carrier_code="IC",
            station_id="33506",
            station_name="Warszawa Centralna -> Krakow Glowny",
            schedule_id="1300",
            order_id="1",
        ),
        TrackedRouteConfig(
            route_id="GDN-WAW-EIP3500",
            train_number="EIP 3500",
            carrier_code="IC",
            station_id="13900",
            station_name="Gdansk Glowny -> Warszawa Centralna",
            schedule_id="3500",
            order_id="1",
        ),
    ]


def _make_snapshot(
    *,
    route_key: str = "WAW-KRK-IC1300",
    train_number: str = "IC 1300",
    station_id: str = "33506",
    station_name: str = "Warszawa Centralna -> Krakow Glowny",
    operating_date: str = "2026-12-17",
    delay_minutes: int = 0,
    status: TrainStatus = TrainStatus.RUNNING,
    recorded_at: str = "2026-12-17T08:00:00Z",
    data_version: str = "v1",
) -> TrainSnapshot:
    return TrainSnapshot(
        route_key=route_key,
        train_number=train_number,
        station_id=station_id,
        station_name=station_name,
        operating_date=operating_date,
        schedule_id="1300",
        order_id="1",
        data_version=data_version,
        train_status=status,
        arrival_delay_minutes=delay_minutes,
        departure_delay_minutes=delay_minutes,
        effective_delay_minutes=delay_minutes,
        recorded_at=recorded_at,
    )


async def test_delay_threshold_and_cancellation_triggers(temp_db: SqliteStorage) -> None:
    temp_db.sync_tracked_routes(_route_configs())
    now = datetime(2026, 12, 17, 8, 0, 0, tzinfo=UTC)
    engine = AlertEngine(
        temp_db,
        delay_threshold_minutes=15,
        cooldown_minutes=60,
        alert_on_cancellation=True,
        now_fn=lambda: now,
    )

    # Below threshold -> no alert
    assert await engine.process_snapshot(_make_snapshot(delay_minutes=14)) is None
    assert await engine.process_snapshot(_make_snapshot(delay_minutes=-3)) is None

    # Exact threshold (15m) -> delay alert
    res_delay = await engine.process_snapshot(_make_snapshot(delay_minutes=15))
    assert res_delay is not None
    assert res_delay.event.alert_type == AlertType.DELAY
    assert res_delay.event.observed_delay_minutes == 15
    assert res_delay.channel == "console"
    assert res_delay.delivery_status == "sent"

    # Cancellation on second route even with 0 delay -> cancellation alert
    res_cancel = await engine.process_snapshot(
        _make_snapshot(
            route_key="GDN-WAW-EIP3500",
            train_number="EIP 3500",
            station_id="13900",
            delay_minutes=0,
            status=TrainStatus.CANCELLED,
        )
    )
    assert res_cancel is not None
    assert res_cancel.event.alert_type == AlertType.CANCELLATION


async def test_cooldown_prevents_spam_across_flapping_and_expires_after_60m(
    temp_db: SqliteStorage,
) -> None:
    temp_db.sync_tracked_routes(_route_configs())
    clock = [datetime(2026, 12, 17, 8, 0, 0, tzinfo=UTC)]
    engine = AlertEngine(
        temp_db,
        delay_threshold_minutes=15,
        cooldown_minutes=60,
        now_fn=lambda: clock[0],
    )

    # Initial breach at 08:00
    first = await engine.process_snapshot(_make_snapshot(delay_minutes=22))
    assert first is not None
    assert first.event.cooldown_until == "2026-12-17T09:00:00Z"

    # Repeated higher breach at 08:15 -> suppressed
    clock[0] += timedelta(minutes=15)
    assert (
        await engine.process_snapshot(_make_snapshot(delay_minutes=30, data_version="v2")) is None
    )

    # Recovery to +2m at 08:25, then re-breach +19m at 08:45 -> still suppressed within 60m cooldown
    clock[0] += timedelta(minutes=10)
    assert await engine.process_snapshot(_make_snapshot(delay_minutes=2, data_version="v3")) is None
    clock[0] += timedelta(minutes=20)
    assert (
        await engine.process_snapshot(_make_snapshot(delay_minutes=19, data_version="v4")) is None
    )

    # At 08:59:59 -> still suppressed
    clock[0] = datetime(2026, 12, 17, 8, 59, 59, tzinfo=UTC)
    assert (
        await engine.process_snapshot(_make_snapshot(delay_minutes=20, data_version="v5")) is None
    )

    # At 09:00:00 -> cooldown expired, new alert allowed
    clock[0] = datetime(2026, 12, 17, 9, 0, 0, tzinfo=UTC)
    renewed = await engine.process_snapshot(_make_snapshot(delay_minutes=20, data_version="v6"))
    assert renewed is not None
    assert renewed.event.sent_at == "2026-12-17T09:00:00Z"
    assert renewed.event.cooldown_until == "2026-12-17T10:00:00Z"


async def test_cooldown_persists_across_restart_and_isolates_alert_types_and_dates(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{(tmp_path / 'restart_alerts.db').as_posix()}"
    t0 = datetime(2026, 12, 17, 8, 0, 0, tzinfo=UTC)

    storage1 = SqliteStorage(db_url)
    storage1.initialize()
    storage1.sync_tracked_routes(_route_configs())
    engine1 = AlertEngine(
        storage1, delay_threshold_minutes=15, cooldown_minutes=60, now_fn=lambda: t0
    )
    assert (await engine1.process_snapshot(_make_snapshot(delay_minutes=18))) is not None
    storage1.close()

    # Simulate process restart 30 minutes later with fresh SqliteStorage and AlertEngine
    t_restart = t0 + timedelta(minutes=30)
    storage2 = SqliteStorage(db_url)
    storage2.initialize()
    try:
        engine2 = AlertEngine(
            storage2,
            delay_threshold_minutes=15,
            cooldown_minutes=60,
            now_fn=lambda: t_restart,
        )
        # Same route, operating_date, and delay type -> suppressed
        assert await engine2.process_snapshot(_make_snapshot(delay_minutes=25)) is None

        # Escalation to cancellation on same route/day -> independent alert_type fires
        cancel_res = await engine2.process_snapshot(
            _make_snapshot(delay_minutes=25, status=TrainStatus.CANCELLED)
        )
        assert cancel_res is not None
        assert cancel_res.event.alert_type == AlertType.CANCELLATION

        # Next operating_date -> independent cooldown fires
        next_day = await engine2.process_snapshot(
            _make_snapshot(operating_date="2026-12-18", delay_minutes=20)
        )
        assert next_day is not None
        assert next_day.event.alert_type == AlertType.DELAY
    finally:
        storage2.close()


async def test_in_memory_fallback_dedup_without_storage() -> None:
    clock = [datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)]
    engine = AlertEngine(
        storage=None,
        delay_threshold_minutes=15,
        cooldown_minutes=60,
        now_fn=lambda: clock[0],
    )
    snap = _make_snapshot(delay_minutes=17)
    assert await engine.process_snapshot(snap) is not None
    clock[0] += timedelta(minutes=30)
    assert await engine.process_snapshot(snap) is None
    clock[0] += timedelta(minutes=30)
    assert await engine.process_snapshot(snap) is not None


async def test_failed_webhook_records_cooldown_and_never_leaks_secret_url(
    temp_db: SqliteStorage,
    caplog: object,
) -> None:
    temp_db.sync_tracked_routes(_route_configs())
    secret_hook = "https://hooks.example.com/services/SUPER_SECRET_WEBHOOK_TOKEN"
    clock = [datetime(2026, 12, 17, 11, 0, 0, tzinfo=UTC)]

    transport = httpx.MockTransport(lambda req: httpx.Response(500, json={"error": "boom"}))
    async with httpx.AsyncClient(transport=transport) as client:
        engine = AlertEngine(
            temp_db,
            webhook_url=SecretStr(secret_hook),
            now_fn=lambda: clock[0],
            getaddrinfo_fn=lambda host, port, **kw: [(2, 1, 6, "", ("93.184.216.34", port))],
            http_client=client,
        )
        root_logger = logging.getLogger("plk_monitor.alerts")
        flt = RedactingFilter()
        root_logger.addFilter(flt)
        try:
            result = await engine.process_snapshot(_make_snapshot(delay_minutes=21))
        finally:
            root_logger.removeFilter(flt)

        assert result is not None
        assert result.channel == "webhook"
        assert result.delivery_status == "failed"

        # Subsequent poll within cooldown is still suppressed (no webhook retry storm)
        clock[0] += timedelta(minutes=5)
        assert await engine.process_snapshot(_make_snapshot(delay_minutes=25)) is None

    row = temp_db.connection.execute("SELECT channel, delivery_status FROM sent_alerts;").fetchone()
    assert row is not None
    assert row["channel"] == "webhook"
    assert row["delivery_status"] == "failed"
    assert secret_hook not in getattr(caplog, "text", "")


async def test_cooldown_is_scoped_per_course_on_same_station(temp_db: SqliteStorage) -> None:
    temp_db.sync_tracked_routes(_route_configs())
    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    engine = AlertEngine(
        temp_db,
        delay_threshold_minutes=15,
        cooldown_minutes=60,
        now_fn=lambda: now,
    )

    train_a = _make_snapshot(delay_minutes=20).model_copy(
        update={"schedule_id": "2027", "order_id": "101", "train_number": "IC 1300"}
    )
    train_b = _make_snapshot(delay_minutes=25).model_copy(
        update={"schedule_id": "2027", "order_id": "102", "train_number": "REG 30512"}
    )

    res_a = await engine.process_snapshot(train_a)
    res_b = await engine.process_snapshot(train_b)
    assert res_a is not None
    assert res_b is not None
    assert res_a.event.course_key == "2027:101"
    assert res_b.event.course_key == "2027:102"
    assert res_a.event.dedup_key != res_b.event.dedup_key

    # Same train_a within cooldown is still suppressed
    assert await engine.process_snapshot(train_a) is None
