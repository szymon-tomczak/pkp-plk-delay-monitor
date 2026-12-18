"""CLI entrypoint, single-poller service loop, and ASGI runtime factory."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
import uvicorn
from fastapi import FastAPI
from pydantic import ValidationError

from plk_monitor.alerts import AlertEngine
from plk_monitor.api_contract import (
    ApiContractError,
    LivePlkApiClient,
    MockPlkApiClient,
    TrainDataProvider,
)
from plk_monitor.cache import CacheProtocol, InMemoryTTLCache
from plk_monitor.config import Settings, TrackedRouteConfig, load_settings, validate_runtime_secrets
from plk_monitor.daily_stats import DailyReportGenerator, is_daily_report_due
from plk_monitor.http_client import PlkAuthError, PlkHttpError, ResilientHttpClient
from plk_monitor.logging_config import configure_logging
from plk_monitor.models import (
    DailyNetworkStats,
    OperationsDeltaPage,
    ScheduleTrainMeta,
    TrainOperationRecord,
    TrainSnapshot,
    TrainStatus,
)
from plk_monitor.quota import DualWindowBudgeter, QuotaExhaustedError, RequestPurpose
from plk_monitor.scheduler import AdaptiveScheduler, PollingMode
from plk_monitor.storage import SqliteStorage, StorageProtocol
from plk_monitor.web import STATUS_CACHE_KEY, create_app

logger = logging.getLogger(__name__)

_LAST_DATA_VERSION_KEY = "last_data_version"
_LAST_POLL_AT_KEY = "last_poll_at"
_POLLING_MODE_KEY = "polling_mode"
_LAST_DAILY_REPORT_DATE_KEY = "last_daily_report_date"
_LAST_SCHEDULES_SYNC_KEY = "last_schedules_sync"
_LAST_SCHEDULES_VERSION_KEY = "last_schedules_version"
_MAX_PAGES_PER_TICK = 10
_OPERATIONS_PAGE_SIZE = 2500


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(tz=UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _local_dt_to_utc_iso(dt: datetime | None, local_tz: ZoneInfo) -> str | None:
    if dt is None:
        return None
    localized = dt.replace(tzinfo=local_tz) if dt.tzinfo is None else dt
    return localized.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True, slots=True)
class PollCycleResult:
    """Structured outcome of a single PollerService tick."""

    outcome: Literal["ok", "unchanged", "quota_exhausted", "upstream_error", "auth_error"]
    mode: PollingMode
    next_interval_seconds: int
    snapshots_persisted: int = 0
    alerts_triggered: int = 0
    data_version: str | None = None
    error_type: str | None = None


class PollerService:
    """Single-poller orchestrator coordinating budgeter, scheduler, cache, DB, and alerts."""

    def __init__(
        self,
        settings: Settings,
        storage: StorageProtocol,
        cache: CacheProtocol,
        budgeter: DualWindowBudgeter,
        scheduler: AdaptiveScheduler,
        alerts: AlertEngine,
        provider: TrainDataProvider,
        *,
        report_generator: DailyReportGenerator | None = None,
        now_fn: Callable[[], datetime] | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        bill_mock_quota: bool | None = None,
    ) -> None:
        self._settings = settings
        self._storage = storage
        self._cache = cache
        self._budgeter = budgeter
        self._scheduler = scheduler
        self._alerts = alerts
        self._provider = provider
        self._report_generator = report_generator
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))
        self._sleep_fn = sleep_fn
        self._app_tz = ZoneInfo(settings.TIMEZONE)
        self._bill_mock_quota = (
            isinstance(provider, MockPlkApiClient) if bill_mock_quota is None else bill_mock_quota
        )

        self._routes_by_station_schedule: dict[tuple[str, str], TrackedRouteConfig] = {}
        self._routes_by_station_train: dict[tuple[str, str], TrackedRouteConfig] = {}
        self._routes_by_station: dict[str, TrackedRouteConfig] = {}
        for route in settings.tracked_routes:
            if route.schedule_id:
                self._routes_by_station_schedule[(route.station_id, route.schedule_id)] = route
            self._routes_by_station_train[(route.station_id, route.train_number)] = route
            self._routes_by_station.setdefault(route.station_id, route)

        self._latest_by_route: dict[str, TrainSnapshot] = {}
        self._schedule_meta: dict[tuple[str, str], ScheduleTrainMeta] = {}
        self._last_schedules_version: str | None = None
        self._poll_lock = asyncio.Lock()
        self._rehydrate_latest_from_storage()

    def _rehydrate_latest_from_storage(self) -> None:
        for route in self._settings.tracked_routes:
            snaps = self._storage.get_latest_snapshots(route_key=route.route_id, limit=1)
            if snaps:
                self._latest_by_route[route.route_id] = snaps[0]
        if not self._latest_by_route:
            for snap in self._storage.get_latest_snapshots(limit=200):
                self._latest_by_route.setdefault(snap.route_key, snap)
        self._schedule_meta = self._storage.get_schedule_metadata_map()
        self._last_schedules_version = self._storage.get_poller_state(_LAST_SCHEDULES_VERSION_KEY)

    def _station_ids(self) -> list[str]:
        return list(dict.fromkeys(r.station_id for r in self._settings.tracked_routes))

    def _carriers_include(self) -> list[str] | None:
        routes = self._settings.tracked_routes
        if not routes or any(r.carrier_code is None for r in routes):
            return None
        return list(dict.fromkeys(r.carrier_code for r in routes if r.carrier_code))

    def _match_route(self, record: TrainOperationRecord) -> TrackedRouteConfig | None:
        if record.schedule_id is not None:
            hit = self._routes_by_station_schedule.get((record.station_id, record.schedule_id))
            if hit is not None:
                return hit
        hit = self._routes_by_station_train.get((record.station_id, record.train_number))
        if hit is not None:
            return hit
        return self._routes_by_station.get(record.station_id)

    def _to_snapshot(
        self,
        record: TrainOperationRecord,
        *,
        data_version: str,
        now_utc: datetime,
    ) -> TrainSnapshot | None:
        route = self._match_route(record)
        if route is None:
            return None

        status = TrainStatus.CANCELLED if record.is_cancelled else record.status
        effective_delay = max(record.arrival_delay_minutes, record.departure_delay_minutes)
        schedule_id = record.schedule_id or route.schedule_id
        order_id = record.order_id or route.order_id
        meta = (
            self._schedule_meta.get((schedule_id, order_id))
            if schedule_id is not None and order_id is not None
            else None
        )
        train_number = (
            meta.train_number if meta is not None else (record.train_number or route.train_number)
        )
        train_name = meta.train_name if meta is not None and meta.train_name else record.train_name
        carrier_code = (
            meta.carrier_code
            if meta is not None and meta.carrier_code
            else (record.carrier_code or route.carrier_code)
        )
        return TrainSnapshot(
            route_key=route.route_id,
            train_number=train_number,
            train_name=train_name,
            carrier_code=carrier_code,
            station_id=record.station_id,
            station_name=record.station_name or route.station_name,
            operating_date=record.operating_date.isoformat(),
            schedule_id=schedule_id,
            order_id=order_id,
            data_version=data_version,
            train_status=status,
            planned_arrival=_local_dt_to_utc_iso(record.planned_arrival_local, self._app_tz),
            actual_arrival=_local_dt_to_utc_iso(record.actual_arrival_local, self._app_tz),
            arrival_delay_minutes=record.arrival_delay_minutes,
            planned_departure=_local_dt_to_utc_iso(record.planned_departure_local, self._app_tz),
            actual_departure=_local_dt_to_utc_iso(record.actual_departure_local, self._app_tz),
            departure_delay_minutes=record.departure_delay_minutes,
            effective_delay_minutes=effective_delay,
            recorded_at=now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    async def _call_check_version(self, now_utc: datetime) -> str:
        if self._bill_mock_quota:
            self._budgeter.acquire(RequestPurpose.VERSION_CHECK, now_utc=now_utc)
        result = await self._provider.check_data_version()
        if result.schedules_version:
            self._last_schedules_version = result.schedules_version
            self._storage.set_poller_state(_LAST_SCHEDULES_VERSION_KEY, result.schedules_version)
        return result.data_version

    async def sync_schedule_metadata(
        self,
        *,
        now_utc: datetime | None = None,
        force: bool = False,
    ) -> int:
        """Fetch /api/v1/schedules at most once per operating date/version and cache in SQLite."""
        current_utc = _ensure_utc(now_utc if now_utc is not None else self._now_fn())
        today_local = current_utc.astimezone(self._app_tz).date()
        stations = self._station_ids()
        carriers = self._carriers_include()
        sync_key = (
            f"fullroute-v2:{today_local.isoformat()}:{self._last_schedules_version or 'v0'}:"
            f"{','.join(stations)}:{','.join(carriers or [])}"
        )
        if not force and self._storage.get_poller_state(_LAST_SCHEDULES_SYNC_KEY) == sync_key:
            return 0
        items = await self._provider.fetch_schedules(
            operating_date=today_local,
            stations=stations,
            carriers_include=carriers,
        )
        if items:
            self._storage.upsert_schedule_metadata(items)
            for item in items:
                self._schedule_meta[(item.schedule_id, item.order_id)] = item
        self._storage.set_poller_state(_LAST_SCHEDULES_SYNC_KEY, sync_key)
        logger.info(
            "Schedule metadata synchronized",
            extra={"operating_date": today_local.isoformat(), "routes_cached": len(items)},
        )
        return len(items)

    async def refresh_network_stats(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> DailyNetworkStats | None:
        """Fetch /api/v1/operations/statistics (1 request) and persist in SQLite."""
        current_utc = _ensure_utc(now_utc if now_utc is not None else self._now_fn())
        today_local = current_utc.astimezone(self._app_tz).date()
        if self._bill_mock_quota:
            try:
                self._budgeter.acquire(RequestPurpose.STATISTICS, now_utc=current_utc)
            except QuotaExhaustedError:
                return None
        stats = await self._provider.fetch_daily_statistics(today_local)
        if stats is not None:
            self._storage.upsert_network_stats(stats)
        return stats

    async def _call_fetch_operations(
        self,
        *,
        stations: list[str],
        carriers_include: list[str] | None,
        since: str | None,
        page: int,
        now_utc: datetime,
    ) -> OperationsDeltaPage:
        if self._bill_mock_quota:
            purpose = (
                RequestPurpose.DELTA_FETCH if since is not None else RequestPurpose.BASELINE_FETCH
            )
            self._budgeter.acquire(purpose, now_utc=now_utc)
        return await self._provider.fetch_operations(
            stations=stations,
            carriers_include=carriers_include,
            since=since,
            page=page,
            page_size=_OPERATIONS_PAGE_SIZE,
        )

    async def _fetch_all_pages(
        self,
        *,
        stations: list[str],
        carriers_include: list[str] | None,
        since: str | None,
        now_utc: datetime,
    ) -> tuple[list[OperationsDeltaPage], bool]:
        first_page = await self._call_fetch_operations(
            stations=stations,
            carriers_include=carriers_include,
            since=since,
            page=1,
            now_utc=now_utc,
        )
        pages = [first_page]
        current = first_page
        active_since = since
        page_num = 1
        complete = True
        while current.has_next_page and page_num < _MAX_PAGES_PER_TICK:
            page_num += 1
            try:
                next_page = await self._call_fetch_operations(
                    stations=stations,
                    carriers_include=carriers_include,
                    since=active_since,
                    page=page_num,
                    now_utc=now_utc,
                )
            except QuotaExhaustedError:
                complete = False
                logger.warning(
                    "Stopping pagination early due to quota exhaustion",
                    extra={"fetched_pages": len(pages)},
                )
                break
            if next_page.page == 1 and page_num > 1:
                # HTTP 410 triggered a baseline resync mid-pagination; restart cleanly.
                pages = [next_page]
                current = next_page
                active_since = None
                page_num = 1
                continue
            current = next_page
            pages.append(current)
        if current.has_next_page:
            complete = False
        return pages, complete

    def _ordered_cached_routes(self) -> list[TrainSnapshot]:
        ordered: list[TrainSnapshot] = []
        seen: set[str] = set()
        for route in self._settings.tracked_routes:
            snap = self._latest_by_route.get(route.route_id)
            if snap is not None:
                ordered.append(snap)
                seen.add(route.route_id)
        for route_key, snap in self._latest_by_route.items():
            if route_key not in seen:
                ordered.append(snap)
        return ordered

    async def poll_once(self, *, now_utc: datetime | None = None) -> PollCycleResult:
        """Execute one adaptive polling tick, preserving cache on upstream/quota errors."""
        async with self._poll_lock:
            return await self._poll_once_unlocked(now_utc=now_utc)

    async def _poll_once_unlocked(self, *, now_utc: datetime | None = None) -> PollCycleResult:
        current_utc = _ensure_utc(now_utc if now_utc is not None else self._now_fn())
        quota_status = self._budgeter.get_status(now_utc=current_utc)
        decision = self._scheduler.evaluate(quota_status, now_utc=current_utc)
        self._storage.set_poller_state(_POLLING_MODE_KEY, decision.mode.value)

        last_version = self._storage.get_poller_state(_LAST_DATA_VERSION_KEY)
        stations = self._station_ids()
        carriers = self._carriers_include()

        try:
            if decision.mode == PollingMode.TWO_CALL:
                remote_version = await self._call_check_version(current_utc)
                changed = last_version is None or remote_version != last_version
                if last_version is not None:
                    self._scheduler.record_version_check(changed=changed, now_utc=current_utc)

                if not changed and self._latest_by_route:
                    self._storage.set_poller_state(
                        _LAST_POLL_AT_KEY,
                        current_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    )
                    self._cache.set(
                        STATUS_CACHE_KEY,
                        self._ordered_cached_routes(),
                        ttl_seconds=self._settings.CACHE_TTL_SECONDS,
                        data_version=remote_version,
                        updated_at=current_utc,
                    )
                    return PollCycleResult(
                        outcome="unchanged",
                        mode=decision.mode,
                        next_interval_seconds=decision.interval_seconds,
                        data_version=remote_version,
                    )

                pages, pages_complete = await self._fetch_all_pages(
                    stations=stations,
                    carriers_include=carriers,
                    since=last_version if changed and last_version is not None else None,
                    now_utc=current_utc,
                )
            else:
                pages, pages_complete = await self._fetch_all_pages(
                    stations=stations,
                    carriers_include=carriers,
                    since=last_version,
                    now_utc=current_utc,
                )
                latest_version = pages[-1].data_version
                changed = last_version is None or latest_version != last_version
                if last_version is not None:
                    self._scheduler.record_version_check(changed=changed, now_utc=current_utc)

        except QuotaExhaustedError as exc:
            logger.warning(
                "Poll skipped due to exhausted quota; serving stale-if-error cache",
                extra={"window_type": exc.window_type, "mode": decision.mode.value},
            )
            return PollCycleResult(
                outcome="quota_exhausted",
                mode=decision.mode,
                next_interval_seconds=decision.interval_seconds,
                error_type=type(exc).__name__,
            )
        except PlkAuthError as exc:
            logger.error(
                "Upstream authentication error during poll; preserving existing cache",
                extra={"status_code": exc.status_code, "error_type": type(exc).__name__},
            )
            return PollCycleResult(
                outcome="auth_error",
                mode=decision.mode,
                next_interval_seconds=decision.interval_seconds,
                error_type=type(exc).__name__,
            )
        except (PlkHttpError, ApiContractError, httpx.HTTPError) as exc:
            logger.warning(
                "Upstream poll failed; preserving cache for stale-if-error",
                extra={"error_type": type(exc).__name__, "mode": decision.mode.value},
            )
            return PollCycleResult(
                outcome="upstream_error",
                mode=decision.mode,
                next_interval_seconds=decision.interval_seconds,
                error_type=type(exc).__name__,
            )

        newest_version = pages[-1].data_version
        persisted_snapshots: list[TrainSnapshot] = []
        for page in pages:
            for record in page.operations:
                snapshot = self._to_snapshot(
                    record,
                    data_version=page.data_version,
                    now_utc=current_utc,
                )
                if snapshot is None:
                    continue
                self._storage.upsert_snapshot(snapshot)
                self._latest_by_route[snapshot.route_key] = snapshot
                persisted_snapshots.append(snapshot)

        if pages_complete:
            self._storage.set_poller_state(_LAST_DATA_VERSION_KEY, newest_version)
        else:
            logger.warning(
                "Pagination incomplete; keeping previous data_version cursor to avoid losing pages",
                extra={"fetched_pages": len(pages), "candidate_version": newest_version},
            )
        self._storage.set_poller_state(
            _LAST_POLL_AT_KEY,
            current_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        self._cache.set(
            STATUS_CACHE_KEY,
            self._ordered_cached_routes(),
            ttl_seconds=self._settings.CACHE_TTL_SECONDS,
            data_version=newest_version,
            updated_at=current_utc,
        )

        deliveries = await self._alerts.process_snapshots(persisted_snapshots, now_utc=current_utc)
        next_decision = self._scheduler.evaluate(
            self._budgeter.get_status(now_utc=current_utc),
            now_utc=current_utc,
        )
        return PollCycleResult(
            outcome="ok",
            mode=decision.mode,
            next_interval_seconds=next_decision.interval_seconds,
            snapshots_persisted=len(persisted_snapshots),
            alerts_triggered=len(deliveries),
            data_version=newest_version,
        )

    async def maybe_run_daily_report(self, *, now_utc: datetime | None = None) -> bool:
        """Generate daily artifacts when 23:15 Europe/Warsaw is reached and not yet run today."""
        if self._report_generator is None:
            return False
        current_utc = _ensure_utc(now_utc if now_utc is not None else self._now_fn())
        last_date = self._storage.get_poller_state(_LAST_DAILY_REPORT_DATE_KEY)
        due_date = is_daily_report_due(
            current_utc,
            timezone_name=self._settings.TIMEZONE,
            schedule_time=self._settings.DAILY_STATS_SCHEDULE_TIME,
            last_generated_date=last_date,
        )
        if due_date is None:
            return False
        await self._report_generator.generate(operating_date=due_date)
        self._storage.set_poller_state(_LAST_DAILY_REPORT_DATE_KEY, due_date)
        self._storage.prune_old_records(keep_days=30, now_utc=current_utc)
        return True

    async def run_forever(
        self,
        stop_event: asyncio.Event | None = None,
        *,
        max_cycles: int | None = None,
    ) -> None:
        """Run adaptive polling loop until stop_event is set or max_cycles completes."""
        stop = stop_event or asyncio.Event()
        cycles = 0
        while not stop.is_set():
            result = await self.poll_once()
            await self.maybe_run_daily_report()
            cycles += 1
            if max_cycles is not None and cycles >= max_cycles:
                break

            sleep_seconds = max(1, result.next_interval_seconds)
            if self._sleep_fn is not None:
                await self._sleep_fn(float(sleep_seconds))
                continue
            try:
                await asyncio.wait_for(stop.wait(), timeout=float(sleep_seconds))
            except TimeoutError:
                continue


@dataclass
class AppRuntime:
    """Wired runtime components with clean async/sync teardown."""

    settings: Settings
    storage: SqliteStorage
    cache: InMemoryTTLCache
    budgeter: DualWindowBudgeter
    scheduler: AdaptiveScheduler
    alerts: AlertEngine
    http_client: ResilientHttpClient | None
    provider: TrainDataProvider
    report_generator: DailyReportGenerator
    poller: PollerService

    async def aclose(self) -> None:
        if self.http_client is not None:
            await self.http_client.aclose()
        self.storage.close()


def build_runtime(settings: Settings) -> AppRuntime:
    """Construct and wire storage, quota, scheduler, cache, alerts, provider, and poller."""
    storage = SqliteStorage(settings.DATABASE_URL)
    storage.initialize()
    storage.sync_tracked_routes(settings.tracked_routes)

    cache = InMemoryTTLCache(default_ttl_seconds=settings.CACHE_TTL_SECONDS)
    budgeter = DualWindowBudgeter.from_settings(storage.connection, settings)
    scheduler = AdaptiveScheduler.from_settings(settings)
    alerts = AlertEngine.from_settings(settings, storage=storage)

    http_client: ResilientHttpClient | None = None
    provider: TrainDataProvider
    if settings.DEMO_MODE:
        demo_now_local = datetime.now(tz=ZoneInfo(settings.TIMEZONE))
        provider = MockPlkApiClient(
            settings.FIXTURES_DIR,
            tracked_routes=settings.tracked_routes,
            scenario="delayed",
            operating_date=demo_now_local.date(),
            reference_now_local=demo_now_local,
        )
    else:
        http_client = ResilientHttpClient(settings, budgeter)
        provider = LivePlkApiClient(
            http_client,
            storage=storage,
            tracked_routes=settings.tracked_routes,
        )

    report_generator = DailyReportGenerator(
        settings,
        storage,
        budgeter=budgeter,
        provider=provider,
    )
    poller = PollerService(
        settings,
        storage,
        cache,
        budgeter,
        scheduler,
        alerts,
        provider,
        report_generator=report_generator,
    )
    return AppRuntime(
        settings=settings,
        storage=storage,
        cache=cache,
        budgeter=budgeter,
        scheduler=scheduler,
        alerts=alerts,
        http_client=http_client,
        provider=provider,
        report_generator=report_generator,
        poller=poller,
    )


def create_asgi_app(settings: Settings | None = None) -> FastAPI:
    """FastAPI factory (--factory) running single-worker server + background Single Poller."""
    if settings is None:
        settings = load_settings()
        validate_runtime_secrets(settings)
        configure_logging(level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)

    runtime = build_runtime(settings)
    app = create_app(
        settings,
        runtime.storage,
        runtime.cache,
        budgeter=runtime.budgeter,
        scheduler=runtime.scheduler,
    )

    @contextlib.asynccontextmanager
    async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop_event = asyncio.Event()
        task = asyncio.create_task(
            runtime.poller.run_forever(stop_event),
            name="plk-single-poller",
        )
        try:
            yield
        finally:
            stop_event.set()
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await runtime.aclose()

    app.router.lifespan_context = _lifespan
    return app


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plk-monitor",
        description="PKP PLK Train Delay & Punctuality Monitor",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        default=None,
        help="Run in keyless demo mode using anonymized fixtures/.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to YAML configuration file (default: ./config.yaml).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Execute a single poll cycle and exit.",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate configuration and runtime secrets, then exit.",
    )
    parser.add_argument(
        "--generate-daily-report",
        action="store_true",
        help="Generate daily JSON summary artifacts and exit.",
    )
    return parser


async def _run_cli_oneshot(
    settings: Settings,
    *,
    run_once: bool,
    generate_report: bool,
) -> int:
    runtime = build_runtime(settings)
    try:
        if run_once:
            await runtime.poller.sync_schedule_metadata()
            result = await runtime.poller.poll_once()
            # Re-sync schedule metadata if /data-version reported a newer schedulesVersion
            # or if previously unseen courses were persisted without cached metadata.
            await runtime.poller.sync_schedule_metadata()
            network_stats: DailyNetworkStats | None = None
            if result.outcome != "auth_error":
                network_stats = await runtime.poller.refresh_network_stats()
            logger.info(
                "Single poll cycle completed",
                extra={
                    "outcome": result.outcome,
                    "mode": result.mode.value,
                    "snapshots_persisted": result.snapshots_persisted,
                    "alerts_triggered": result.alerts_triggered,
                    "data_version": result.data_version,
                    "network_total_trains": (
                        network_stats.total_trains if network_stats is not None else None
                    ),
                },
            )
            if result.outcome == "auth_error":
                return 1
        if generate_report:
            artifacts = await runtime.report_generator.generate()
            logger.info(
                "Daily report generated via CLI",
                extra={
                    "operating_date": artifacts.stats.operating_date,
                    "total_runs": artifacts.stats.total_runs,
                    "output_dir": str(artifacts.output_dir),
                },
            )
        return 0
    finally:
        await runtime.aclose()


def main(argv: Sequence[str] | None = None) -> int:
    """Main CLI entrypoint."""
    parser = _build_parser()
    args = parser.parse_args(argv)

    cli_overrides: dict[str, Any] = {}
    if args.demo is True:
        cli_overrides["DEMO_MODE"] = True
    if args.config is not None:
        cli_overrides["CONFIG_FILE"] = args.config

    try:
        settings = load_settings(cli_overrides=cli_overrides)
    except (ValidationError, ValueError) as exc:
        print(f"Configuration validation error: {exc}", file=sys.stderr)
        return 2

    validate_runtime_secrets(settings)
    configure_logging(level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)

    if args.check_config:
        storage = SqliteStorage(settings.DATABASE_URL)
        try:
            storage.initialize()
            storage.sync_tracked_routes(settings.tracked_routes)
        finally:
            storage.close()
        logger.info(
            "Configuration check passed",
            extra={
                "demo_mode": settings.DEMO_MODE,
                "tracked_routes_count": len(settings.tracked_routes),
                "effective_hourly_cap": settings.effective_hourly_cap,
                "effective_daily_cap": settings.effective_daily_cap,
            },
        )
        return 0

    if args.once or args.generate_daily_report:
        return asyncio.run(
            _run_cli_oneshot(
                settings,
                run_once=bool(args.once),
                generate_report=bool(args.generate_daily_report),
            )
        )

    app = create_asgi_app(settings)
    config = uvicorn.Config(
        app,
        host=settings.API_HOST,
        port=settings.API_PORT,
        workers=1,
        server_header=False,
        log_config=None,
    )
    server = uvicorn.Server(config)
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
