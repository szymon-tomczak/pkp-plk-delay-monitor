"""FastAPI /health and /status endpoints reading strictly from cache and SQLite."""

from __future__ import annotations

import logging
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import uuid4

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator

from plk_monitor.cache import CacheProtocol
from plk_monitor.config import Settings
from plk_monitor.logging_config import redact_value
from plk_monitor.models import QuotaStatus, TrainSnapshot
from plk_monitor.quota import DualWindowBudgeter
from plk_monitor.scheduler import AdaptiveScheduler
from plk_monitor.storage import SqliteStorage, StorageProtocol

logger = logging.getLogger(__name__)

STATUS_CACHE_KEY = "status"
_ROUTE_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,32}\Z", re.ASCII)

_SAFE_SNAPSHOT_FIELDS: frozenset[str] = frozenset(
    {
        "route_key",
        "train_number",
        "train_name",
        "carrier_code",
        "station_id",
        "station_name",
        "operating_date",
        "schedule_id",
        "order_id",
        "data_version",
        "train_status",
        "planned_arrival",
        "actual_arrival",
        "arrival_delay_minutes",
        "planned_departure",
        "actual_departure",
        "departure_delay_minutes",
        "effective_delay_minutes",
        "recorded_at",
    }
)


def _validate_route_id(value: str | None) -> str | None:
    if value is None:
        return None
    if not _ROUTE_ID_RE.fullmatch(value):
        raise ValueError("route_id must match [A-Za-z0-9_-]{1,32}")
    return value


def _serialize_route_item(item: Any) -> dict[str, Any] | None:
    if isinstance(item, TrainSnapshot):
        return item.model_dump(mode="json")
    if isinstance(item, dict):
        cleaned: dict[str, Any] = {k: v for k, v in item.items() if k in _SAFE_SNAPSHOT_FIELDS}
        if "route_key" not in cleaned and isinstance(item.get("route_id"), str):
            cleaned["route_key"] = item["route_id"]
        if cleaned:
            return dict(redact_value(cleaned))
    return None


def _extract_routes(payload: Any) -> list[dict[str, Any]]:
    raw_items: Any
    if isinstance(payload, dict):
        raw_items = payload.get("routes")
        if raw_items is None:
            raw_items = payload.get("snapshots")
    elif isinstance(payload, (list, tuple)):
        raw_items = payload
    else:
        return []

    if not isinstance(raw_items, (list, tuple)):
        return []

    routes: list[dict[str, Any]] = []
    for item in raw_items:
        serialized = _serialize_route_item(item)
        if serialized is not None:
            routes.append(serialized)
    return routes


def _read_quota_status(
    settings: Settings,
    storage: StorageProtocol,
    budgeter: DualWindowBudgeter | None,
    now_utc: datetime,
) -> QuotaStatus | None:
    if budgeter is not None:
        return budgeter.get_status(now_utc=now_utc)
    if isinstance(storage, SqliteStorage):
        return DualWindowBudgeter.from_settings(
            storage.connection,
            settings,
            now_fn=lambda: now_utc,
        ).get_status(now_utc=now_utc)
    return None


def create_app(
    settings: Settings,
    storage: StorageProtocol,
    cache: CacheProtocol,
    *,
    budgeter: DualWindowBudgeter | None = None,
    scheduler: AdaptiveScheduler | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> FastAPI:
    """Create the FastAPI application serving /health and /status without upstream API calls."""
    docs_url = "/docs" if settings.API_DOCS_ENABLED else None
    redoc_url = "/redoc" if settings.API_DOCS_ENABLED else None
    openapi_url = "/openapi.json" if settings.API_DOCS_ENABLED else None

    app = FastAPI(
        title="PKP PLK Delay & Punctuality Monitor",
        version="0.1.0",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
    )
    utc_now = now_fn or (lambda: datetime.now(tz=UTC))

    @app.middleware("http")
    async def _security_headers_middleware(
        request: Request, call_next: Callable[[Request], Any]
    ) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        request_id = str(uuid4())
        logger.exception(
            "Unhandled API error",
            extra={
                "request_id": request_id,
                "path": request.url.path,
                "method": request.method,
                "error_type": type(exc).__name__,
            },
        )
        return JSONResponse(
            status_code=500,
            content={"error": "internal_server_error", "request_id": request_id},
        )

    @app.get("/health")
    async def get_health() -> JSONResponse:
        try:
            db_ok = storage.health_check()
        except sqlite3.Error:
            db_ok = False

        if not db_ok:
            return JSONResponse(
                status_code=503,
                content={"status": "unhealthy", "db": "error"},
            )

        entry, is_stale = cache.get_with_stale(STATUS_CACHE_KEY)
        health_status = "ok" if (entry is not None and not is_stale) else "degraded"
        return JSONResponse(
            status_code=200,
            content={
                "status": health_status,
                "db": "ok",
                "cache_initialized": entry is not None,
                "stale": is_stale,
                "demo_mode": settings.DEMO_MODE,
            },
        )

    @app.get("/status")
    async def get_status(
        route_id: Annotated[
            str | None,
            Query(min_length=1, max_length=32),
            AfterValidator(_validate_route_id),
        ] = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    ) -> JSONResponse:
        entry, is_stale = cache.get_with_stale(STATUS_CACHE_KEY)
        if entry is None:
            return JSONResponse(
                status_code=503,
                content={
                    "error": "service_unavailable",
                    "data_status": "unavailable",
                    "detail": "Monitor cache is not yet initialized.",
                },
            )

        all_routes = _extract_routes(entry.payload)
        if route_id is not None:
            filtered = [r for r in all_routes if r.get("route_key") == route_id]
        else:
            filtered = all_routes

        total_routes = len(filtered)
        paged_routes = filtered[offset : offset + limit]

        now_dt = utc_now()
        now_dt = now_dt.replace(tzinfo=UTC) if now_dt.tzinfo is None else now_dt.astimezone(UTC)

        quota_status = _read_quota_status(settings, storage, budgeter, now_dt)
        if quota_status is not None:
            quota_payload: dict[str, Any] = quota_status.model_dump(mode="json")
        else:
            quota_payload = {
                "hourly_used": 0,
                "hourly_cap": settings.effective_hourly_cap,
                "daily_used": 0,
                "daily_cap": settings.effective_daily_cap,
                "retry_reserve_remaining": settings.RETRY_RESERVE_DAILY,
                "delta_fetches_today": 0,
            }

        poller_payload: dict[str, Any] = {
            "demo_mode": settings.DEMO_MODE,
            "cache_ttl_seconds": settings.CACHE_TTL_SECONDS,
            "polling_mode": storage.get_poller_state("polling_mode") or "two_call",
            "last_data_version": storage.get_poller_state("last_data_version")
            or entry.data_version,
            "last_poll_at": storage.get_poller_state("last_poll_at") or entry.last_updated_iso,
        }
        if scheduler is not None and quota_status is not None:
            decision = scheduler.evaluate(quota_status, now_utc=now_dt)
            poller_payload["recommended_mode"] = decision.mode.value
            poller_payload["next_interval_seconds"] = decision.interval_seconds
            poller_payload["is_peak_window"] = decision.is_peak
            poller_payload["pacing_guard_active"] = decision.pacing_guard_active

        return JSONResponse(
            status_code=200,
            content={
                "data_status": "stale-if-error" if is_stale else "fresh",
                "stale": is_stale,
                "last_updated": entry.last_updated_iso,
                "data_version": entry.data_version,
                "total_routes": total_routes,
                "limit": limit,
                "offset": offset,
                "routes": paged_routes,
                "quota": quota_payload,
                "poller": poller_payload,
            },
        )

    return app


__all__ = ["STATUS_CACHE_KEY", "create_app"]
