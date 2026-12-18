"""PKP PLK API contract normalization, LivePlkApiClient, and keyless MockPlkApiClient."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from plk_monitor.config import TrackedRouteConfig
from plk_monitor.http_client import (
    CursorExpiredError,
    PlkHttpError,
    QuotaExhaustedError,
    ResilientHttpClient,
)
from plk_monitor.models import (
    DailyNetworkStats,
    DataVersionResult,
    OperationsDeltaPage,
    ScheduleTrainMeta,
    TrainOperationRecord,
    TrainStatus,
)
from plk_monitor.quota import RequestPurpose
from plk_monitor.storage import StorageProtocol

logger = logging.getLogger(__name__)

_FRACTIONAL_SECONDS_RE = re.compile(r"\.(\d+)")
_LAST_DATA_VERSION_KEY = "last_data_version"


class ApiContractError(ValueError):
    """Raised when an upstream API response violates expected schema invariants."""


def _header_ci(headers: Mapping[str, str] | None, name: str) -> str | None:
    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            stripped = value.strip()
            return stripped if stripped else None
    return None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    """Parse ISO-8601 datetime strings tolerating 7-digit .NET fractional seconds and Z."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    # Truncate/pad fractional seconds to max 6 digits for Python 3.11+ compatibility.
    text = _FRACTIONAL_SECONDS_RE.sub(
        lambda m: "." + m.group(1)[:6].ljust(6, "0"),
        text,
        count=1,
    )
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _parse_date(raw: Any, fallback: date | None = None) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, str):
        text = raw.strip()
        if len(text) >= 10:
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                pass
    if fallback is not None:
        return fallback
    raise ApiContractError(f"Invalid or missing operatingDate: {raw!r}")


def _safe_int(value: Any, default: int = 0, *, minimum: int | None = None) -> int:
    if value is None or isinstance(value, bool):
        result = default
    else:
        try:
            result = int(value)
        except (TypeError, ValueError):
            result = default
    if minimum is not None and result < minimum:
        return minimum
    return result


def _safe_bool(value: Any, default: bool = False) -> bool:
    """Parse JSON booleans safely without treating strings like 'false' or '0' as True."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in {"true", "1", "yes", "y"}:
            return True
        if norm in {"false", "0", "no", "n", ""}:
            return False
        return default
    return bool(value)


def _map_train_status(
    raw_status: Any,
    *,
    station_cancelled: bool = False,
) -> tuple[TrainStatus, bool]:
    if station_cancelled:
        return TrainStatus.CANCELLED, True

    code = str(raw_status).strip() if raw_status is not None else ""
    upper = code.upper()
    if upper in {"S", "SCHEDULED", "NOTSTARTED"}:
        return TrainStatus.SCHEDULED, False
    if upper in {"P", "RUNNING", "INPROGRESS"}:
        return TrainStatus.RUNNING, False
    if upper in {"C", "COMPLETED"}:
        return TrainStatus.COMPLETED, False
    if upper in {"X", "CANCELLED"}:
        return TrainStatus.CANCELLED, True
    if upper in {"Q", "PARTIALCANCELLED"}:
        return TrainStatus.RUNNING, False
    return TrainStatus.SCHEDULED, False


def _normalize_removed_trains(raw_removed: Any) -> list[str]:
    if not isinstance(raw_removed, list):
        return []
    result: list[str] = []
    for item in raw_removed:
        if isinstance(item, str):
            val = item.strip()
            if val:
                result.append(val)
        elif isinstance(item, dict):
            sid = item.get("scheduleId") if "scheduleId" in item else item.get("sid")
            oid = item.get("orderId") if "orderId" in item else item.get("oid")
            od = item.get("operatingDate") if "operatingDate" in item else item.get("od")
            if sid is not None and oid is not None and od is not None:
                result.append(f"{sid}:{oid}:{str(od)[:10]}")
            elif sid is not None:
                result.append(str(sid))
    return result


def parse_data_version_response(
    payload: Any,
    headers: Mapping[str, str] | None = None,
) -> DataVersionResult:
    """Parse GET /api/v1/data-version JSON object or bare string with header fallback."""
    header_version = _header_ci(headers, "X-Data-Version")
    header_ts = _parse_iso_datetime(_header_ci(headers, "X-Snapshot-Timestamp"))

    if isinstance(payload, str):
        version = payload.strip().strip('"')
        if not version:
            raise ApiContractError("Empty dataVersion string")
        return DataVersionResult(data_version=version, generated_at=header_ts)

    if not isinstance(payload, dict):
        if header_version:
            return DataVersionResult(data_version=header_version, generated_at=header_ts)
        raise ApiContractError("Expected JSON object or string for /data-version")

    raw_version = payload.get("dataVersion") or payload.get("dv") or header_version
    if not isinstance(raw_version, str) or not raw_version.strip():
        raise ApiContractError("Missing dataVersion in /data-version response")

    generated_at = (
        _parse_iso_datetime(payload.get("timestamp"))
        or _parse_iso_datetime(payload.get("generatedAt"))
        or _parse_iso_datetime(payload.get("ts"))
        or header_ts
    )
    schedules_version = payload.get("schedulesVersion")
    operations_version = payload.get("operationsVersion")

    return DataVersionResult(
        data_version=raw_version.strip(),
        generated_at=generated_at,
        schedules_version=(
            str(schedules_version).strip() if isinstance(schedules_version, str) else None
        ),
        operations_version=(
            str(operations_version).strip() if isinstance(operations_version, str) else None
        ),
    )


def _lookup_route_meta(
    station_id: str,
    schedule_id: str | None,
    route_lookup: Mapping[tuple[str, str], TrackedRouteConfig] | None,
    station_fallback_lookup: Mapping[str, TrackedRouteConfig] | None,
) -> TrackedRouteConfig | None:
    if route_lookup and schedule_id is not None:
        hit = route_lookup.get((station_id, schedule_id))
        if hit is not None:
            return hit
    if station_fallback_lookup:
        return station_fallback_lookup.get(station_id)
    return None


def parse_operations_response(
    payload: Any,
    headers: Mapping[str, str] | None = None,
    *,
    tracked_routes: list[TrackedRouteConfig] | None = None,
    station_filter: set[str] | None = None,
) -> OperationsDeltaPage:
    """Parse /api/v1/operations (full, shortened, or legacy flat payload)."""
    if not isinstance(payload, dict):
        raise ApiContractError("Expected JSON object for /operations response")

    raw_version = (
        payload.get("dataVersion") or payload.get("dv") or _header_ci(headers, "X-Data-Version")
    )
    if not isinstance(raw_version, str) or not raw_version.strip():
        raise ApiContractError("Missing dataVersion in /operations response")
    data_version = raw_version.strip()

    generated_at = (
        _parse_iso_datetime(payload.get("generatedAt"))
        or _parse_iso_datetime(payload.get("ts"))
        or _parse_iso_datetime(_header_ci(headers, "X-Snapshot-Timestamp"))
    )

    pagination = payload.get("pagination") or payload.get("pg") or {}
    if not isinstance(pagination, dict):
        pagination = {}
    page = _safe_int(
        pagination.get("page") if "page" in pagination else pagination.get("p"), 1, minimum=1
    )
    has_next_page = _safe_bool(
        pagination.get("hasNextPage")
        if "hasNextPage" in pagination
        else pagination.get("hn", False),
        False,
    )

    raw_stations = payload.get("stations")
    if raw_stations is None:
        raw_stations = payload.get("st")
    station_names: dict[str, str] = {}
    if isinstance(raw_stations, dict):
        station_names = {str(k): str(v) for k, v in raw_stations.items() if v is not None}

    route_lookup: dict[tuple[str, str], TrackedRouteConfig] = {}
    station_fallback_lookup: dict[str, TrackedRouteConfig] = {}
    if tracked_routes:
        for route in tracked_routes:
            if route.schedule_id:
                route_lookup[(route.station_id, route.schedule_id)] = route
            station_fallback_lookup.setdefault(route.station_id, route)

    records: list[TrainOperationRecord] = []

    # Branch 1: Verified Swagger full/shortened nested trains -> stations payload
    trains_list = payload.get("trains")
    if trains_list is None:
        trains_list = payload.get("tr")

    if isinstance(trains_list, list):
        for train in trains_list:
            if not isinstance(train, dict):
                continue
            sid_raw = train.get("scheduleId") if "scheduleId" in train else train.get("sid")
            oid_raw = train.get("orderId") if "orderId" in train else train.get("oid")
            schedule_id = str(sid_raw) if sid_raw is not None else None
            order_id = str(oid_raw) if oid_raw is not None else None
            op_date = _parse_date(
                train.get("operatingDate") if "operatingDate" in train else train.get("od"),
                fallback=generated_at.date() if generated_at else datetime.now(tz=UTC).date(),
            )
            raw_train_status = (
                train.get("trainStatus") if "trainStatus" in train else train.get("s")
            )
            raw_train_number = train.get("trainNumber")
            raw_train_name = train.get("trainName") or train.get("name")
            raw_carrier = train.get("carrierCode")

            train_stations = train.get("stations")
            if train_stations is None:
                train_stations = train.get("st")
            if not isinstance(train_stations, list):
                continue

            for st in train_stations:
                if not isinstance(st, dict):
                    continue
                st_id_raw = st.get("stationId") if "stationId" in st else st.get("id")
                if st_id_raw is None:
                    continue
                station_id = str(st_id_raw)
                if station_filter and station_id not in station_filter:
                    continue

                route_meta = _lookup_route_meta(
                    station_id, schedule_id, route_lookup, station_fallback_lookup
                )
                station_name = (
                    station_names.get(station_id)
                    or (route_meta.station_name if route_meta else None)
                    or f"Station {station_id}"
                )
                train_number = (
                    str(raw_train_number).strip()
                    if isinstance(raw_train_number, str) and raw_train_number.strip()
                    else (
                        route_meta.train_number if route_meta else f"TRN {schedule_id or 'UNKNOWN'}"
                    )
                )
                train_name = (
                    str(raw_train_name).strip()
                    if isinstance(raw_train_name, str) and raw_train_name.strip()
                    else None
                )
                carrier_code = (
                    str(raw_carrier).strip()
                    if isinstance(raw_carrier, str) and raw_carrier.strip()
                    else (route_meta.carrier_code if route_meta else None)
                )

                is_cancelled_flag = _safe_bool(
                    st.get("isCancelled") if "isCancelled" in st else st.get("cn", False),
                    False,
                )
                status, is_cancelled = _map_train_status(
                    raw_train_status,
                    station_cancelled=is_cancelled_flag,
                )

                planned_arr = _parse_iso_datetime(
                    st.get("plannedArrival") if "plannedArrival" in st else st.get("pa")
                )
                actual_arr = _parse_iso_datetime(
                    st.get("actualArrival") if "actualArrival" in st else st.get("aa")
                )
                planned_dep = _parse_iso_datetime(
                    st.get("plannedDeparture") if "plannedDeparture" in st else st.get("pd")
                )
                actual_dep = _parse_iso_datetime(
                    st.get("actualDeparture") if "actualDeparture" in st else st.get("ad")
                )
                arr_delay = _safe_int(
                    st.get("arrivalDelayMinutes") if "arrivalDelayMinutes" in st else st.get("adm"),
                    0,
                    minimum=-120,
                )
                dep_delay = _safe_int(
                    st.get("departureDelayMinutes")
                    if "departureDelayMinutes" in st
                    else st.get("ddm"),
                    0,
                    minimum=-120,
                )

                records.append(
                    TrainOperationRecord(
                        schedule_id=schedule_id,
                        order_id=order_id,
                        operating_date=op_date,
                        train_number=train_number,
                        train_name=train_name,
                        carrier_code=carrier_code,
                        station_id=station_id,
                        station_name=station_name,
                        planned_arrival_local=planned_arr,
                        actual_arrival_local=actual_arr,
                        arrival_delay_minutes=arr_delay,
                        planned_departure_local=planned_dep,
                        actual_departure_local=actual_dep,
                        departure_delay_minutes=dep_delay,
                        status=status,
                        is_cancelled=is_cancelled,
                    )
                )

    # Branch 2: Legacy/abstract flat operations list fallback
    elif isinstance(payload.get("operations"), list):
        for item in payload["operations"]:
            if not isinstance(item, dict):
                continue
            station_id = str(item.get("stationId", "")).strip()
            if not station_id:
                continue
            if station_filter and station_id not in station_filter:
                continue
            is_cancelled_flag = _safe_bool(item.get("isCancelled", False), False)
            status, is_cancelled = _map_train_status(
                item.get("status"),
                station_cancelled=is_cancelled_flag,
            )
            records.append(
                TrainOperationRecord(
                    schedule_id=(
                        str(item["scheduleId"]) if item.get("scheduleId") is not None else None
                    ),
                    order_id=str(item["orderId"]) if item.get("orderId") is not None else None,
                    operating_date=_parse_date(
                        item.get("operatingDate"),
                        fallback=generated_at.date()
                        if generated_at
                        else datetime.now(tz=UTC).date(),
                    ),
                    train_number=str(item.get("trainNumber", "UNKNOWN")),
                    train_name=(
                        str(item["trainName"]).strip()
                        if isinstance(item.get("trainName"), str) and item["trainName"].strip()
                        else None
                    ),
                    carrier_code=(
                        str(item["carrierCode"]) if item.get("carrierCode") is not None else None
                    ),
                    station_id=station_id,
                    station_name=str(item.get("stationName") or f"Station {station_id}"),
                    planned_arrival_local=_parse_iso_datetime(item.get("plannedArrival")),
                    actual_arrival_local=_parse_iso_datetime(item.get("actualArrival")),
                    arrival_delay_minutes=_safe_int(
                        item.get("arrivalDelayMinutes"), 0, minimum=-120
                    ),
                    planned_departure_local=_parse_iso_datetime(item.get("plannedDeparture")),
                    actual_departure_local=_parse_iso_datetime(item.get("actualDeparture")),
                    departure_delay_minutes=_safe_int(
                        item.get("departureDelayMinutes"), 0, minimum=-120
                    ),
                    status=status,
                    is_cancelled=is_cancelled,
                )
            )

    raw_removed = payload.get("removedTrains")
    if raw_removed is None:
        raw_removed = payload.get("rm")
    removed_trains = _normalize_removed_trains(raw_removed)

    return OperationsDeltaPage(
        data_version=data_version,
        generated_at=generated_at,
        operations=records,
        removed_trains=removed_trains,
        page=page,
        has_next_page=has_next_page,
    )


def parse_statistics_response(
    payload: Any,
    *,
    fallback_date: date | None = None,
) -> DailyNetworkStats | None:
    """Parse /api/v1/operations/statistics (Swagger OperationStatisticsDto or legacy fixture)."""
    if payload is None:
        return None
    if not isinstance(payload, dict):
        raise ApiContractError("Expected JSON object for /operations/statistics response")
    if not payload:
        return None

    op_date = _parse_date(
        payload.get("date") or payload.get("operatingDate"),
        fallback=fallback_date,
    )

    if "totalTrains" in payload:
        cancelled = _safe_int(payload.get("cancelled"), 0, minimum=0)
        partial_cancelled = _safe_int(payload.get("partialCancelled"), 0, minimum=0)
        return DailyNetworkStats(
            operating_date=op_date,
            total_trains=_safe_int(payload.get("totalTrains"), 0, minimum=0),
            on_time_count=0,
            delayed_count=0,
            cancelled_count=cancelled + partial_cancelled,
            not_started_count=_safe_int(payload.get("notStarted"), 0, minimum=0),
            in_progress_count=_safe_int(payload.get("inProgress"), 0, minimum=0),
            completed_count=_safe_int(payload.get("completed"), 0, minimum=0),
            partial_cancelled_count=partial_cancelled,
        )

    return DailyNetworkStats(
        operating_date=op_date,
        total_trains=_safe_int(payload.get("total"), 0, minimum=0),
        on_time_count=_safe_int(payload.get("onTime"), 0, minimum=0),
        delayed_count=_safe_int(payload.get("delayed"), 0, minimum=0),
        cancelled_count=_safe_int(payload.get("cancelled"), 0, minimum=0),
    )


def _extract_schedule_station_dict(payload: dict[str, Any]) -> dict[str, str]:
    """Extract {station_id: station_name} from /api/v1/schedules dictionaries payload."""
    station_map: dict[str, str] = {}

    def _ingest(raw: Any) -> None:
        if isinstance(raw, dict):
            for key, val in raw.items():
                if isinstance(val, str) and val.strip():
                    station_map[str(key).strip()] = val.strip()
                elif isinstance(val, dict):
                    name = val.get("name") or val.get("stationName") or val.get("nm")
                    if isinstance(name, str) and name.strip():
                        station_map[str(key).strip()] = name.strip()
        elif isinstance(raw, list):
            for entry in raw:
                if not isinstance(entry, dict):
                    continue
                sid = (
                    entry.get("id")
                    if "id" in entry
                    else (entry.get("stationId") if "stationId" in entry else entry.get("sid"))
                )
                name = (
                    entry.get("name")
                    or entry.get("stationName")
                    or entry.get("nm")
                    or entry.get("sn")
                )
                if sid is not None and isinstance(name, str) and name.strip():
                    station_map[str(sid).strip()] = name.strip()

    _ingest(payload.get("stations"))
    for dict_key in ("dictionaries", "dict"):
        nested = payload.get(dict_key)
        if isinstance(nested, dict):
            _ingest(nested.get("stations"))
            _ingest(nested.get("st"))
    return station_map


def _resolve_station_stop_name(
    stop: dict[str, Any],
    station_map: dict[str, str],
) -> str | None:
    for key in ("stationName", "name", "sn", "nm"):
        val = stop.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for id_key in ("stationId", "sid", "id"):
        raw_id = stop.get(id_key)
        if raw_id is not None:
            mapped = station_map.get(str(raw_id).strip())
            if mapped:
                return mapped
    return None


def _extract_route_endpoints(
    route: dict[str, Any],
    station_map: dict[str, str],
) -> tuple[str | None, str | None]:
    raw_stations = route.get("stations") if "stations" in route else route.get("st")
    origin: str | None = None
    destination: str | None = None

    if isinstance(raw_stations, list):
        valid_stops = [st for st in raw_stations if isinstance(st, dict)]
        if len(valid_stops) >= 2:
            order_keys = ("orderNumber", "order", "sequence", "lp", "on")

            def _stop_sort_key(indexed: tuple[int, dict[str, Any]]) -> tuple[int, int]:
                idx, st = indexed
                for ok in order_keys:
                    raw_ord = st.get(ok)
                    if isinstance(raw_ord, int) and not isinstance(raw_ord, bool):
                        return (raw_ord, idx)
                return (idx, idx)

            ordered = [st for _, st in sorted(enumerate(valid_stops), key=_stop_sort_key)]
            origin = _resolve_station_stop_name(ordered[0], station_map)
            destination = _resolve_station_stop_name(ordered[-1], station_map)

    if origin is None:
        for key in ("originStationName", "startStationName", "originStation", "startStation"):
            val = route.get(key)
            if isinstance(val, str) and val.strip():
                origin = val.strip()
                break
    if destination is None:
        for key in (
            "destinationStationName",
            "endStationName",
            "destinationStation",
            "endStation",
        ):
            val = route.get(key)
            if isinstance(val, str) and val.strip():
                destination = val.strip()
                break
    return origin, destination


def parse_schedules_response(payload: Any) -> list[ScheduleTrainMeta]:
    """Parse GET /api/v1/schedules (full or shortened) into train metadata records."""
    if not isinstance(payload, dict):
        raise ApiContractError("Expected JSON object for /schedules response")

    raw_routes = payload.get("routes")
    if raw_routes is None:
        raw_routes = payload.get("rt")
    if not isinstance(raw_routes, list):
        return []

    station_map = _extract_schedule_station_dict(payload)
    items: list[ScheduleTrainMeta] = []
    for route in raw_routes:
        if not isinstance(route, dict):
            continue
        sid_raw = route.get("scheduleId") if "scheduleId" in route else route.get("sid")
        oid_raw = route.get("orderId") if "orderId" in route else route.get("oid")
        if sid_raw is None or oid_raw is None:
            continue
        schedule_id = str(sid_raw).strip()
        order_id = str(oid_raw).strip()
        if not schedule_id or not order_id:
            continue

        raw_carrier = route.get("carrierCode") if "carrierCode" in route else route.get("cc")
        carrier_code = (
            str(raw_carrier).strip()
            if isinstance(raw_carrier, str) and raw_carrier.strip()
            else None
        )

        raw_cat = (
            route.get("commercialCategorySymbol")
            if "commercialCategorySymbol" in route
            else route.get("ccs")
        )
        commercial_category = (
            str(raw_cat).strip() if isinstance(raw_cat, str) and raw_cat.strip() else None
        )

        raw_name = route.get("name") if "name" in route else route.get("nm")
        train_name = (
            str(raw_name).strip() if isinstance(raw_name, str) and raw_name.strip() else None
        )

        raw_nn = route.get("nationalNumber") if "nationalNumber" in route else route.get("nn")
        raw_num = str(raw_nn).strip() if raw_nn is not None and str(raw_nn).strip() else None

        if raw_num is None:
            raw_stations = route.get("stations") if "stations" in route else route.get("st")
            if isinstance(raw_stations, list):
                for st in raw_stations:
                    if not isinstance(st, dict):
                        continue
                    for key in ("departureTrainNumber", "dtn", "arrivalTrainNumber", "atn"):
                        val = st.get(key)
                        if val is not None and str(val).strip():
                            raw_num = str(val).strip()
                            break
                    if raw_num is not None:
                        break

        prefix = commercial_category or carrier_code
        if prefix and raw_num:
            train_number = (
                raw_num
                if raw_num.upper().startswith(prefix.upper() + " ")
                else f"{prefix} {raw_num}"
            )
        elif raw_num:
            train_number = raw_num
        elif prefix:
            train_number = f"{prefix} {order_id}"
        else:
            train_number = f"TRN {schedule_id}"

        origin_station, destination_station = _extract_route_endpoints(route, station_map)

        items.append(
            ScheduleTrainMeta(
                schedule_id=schedule_id,
                order_id=order_id,
                train_number=train_number,
                train_name=train_name,
                carrier_code=carrier_code,
                commercial_category=commercial_category,
                origin_station=origin_station,
                destination_station=destination_station,
            )
        )
    return items


class TrainDataProvider(Protocol):
    """Protocol abstracting live PKP PLK API client and offline fixture mock client."""

    async def check_data_version(self) -> DataVersionResult: ...

    async def fetch_operations(
        self,
        stations: list[str],
        carriers_include: list[str] | None = None,
        since: str | None = None,
        page: int = 1,
        page_size: int = 1000,
    ) -> OperationsDeltaPage: ...

    async def fetch_daily_statistics(self, operating_date: date) -> DailyNetworkStats | None: ...

    async def fetch_schedules(
        self,
        operating_date: date,
        stations: list[str],
        carriers_include: list[str] | None = None,
    ) -> list[ScheduleTrainMeta]: ...


class LivePlkApiClient:
    """Live PKP PLK API v1 provider backed by ResilientHttpClient and cursor persistence."""

    def __init__(
        self,
        http_client: ResilientHttpClient,
        *,
        storage: StorageProtocol | None = None,
        tracked_routes: list[TrackedRouteConfig] | None = None,
    ) -> None:
        self._http = http_client
        self._storage = storage
        self._tracked_routes = tracked_routes or []

    async def check_data_version(self) -> DataVersionResult:
        """Call GET /api/v1/data-version and return normalized DataVersionResult."""
        response = await self._http.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ApiContractError("Invalid JSON in /data-version response") from exc
        return parse_data_version_response(payload, headers=response.headers)

    async def _do_operations_request(
        self,
        *,
        stations: list[str],
        carriers_include: list[str] | None,
        since: str | None,
        page: int,
        page_size: int,
        purpose: RequestPurpose,
    ) -> OperationsDeltaPage:
        params: dict[str, Any] = {
            "page": page,
            "pageSize": min(max(1, page_size), 5000),
            "withPlanned": "true",
        }
        if stations:
            params["stations"] = ",".join(stations)
        if carriers_include:
            params["carriersInclude"] = ",".join(carriers_include)
        if since is not None:
            params["since"] = since

        response = await self._http.get("/operations", purpose=purpose, params=params)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ApiContractError("Invalid JSON in /operations response") from exc
        station_filter = set(stations) if stations else None
        return parse_operations_response(
            payload,
            headers=response.headers,
            tracked_routes=self._tracked_routes,
            station_filter=station_filter,
        )

    async def fetch_operations(
        self,
        stations: list[str],
        carriers_include: list[str] | None = None,
        since: str | None = None,
        page: int = 1,
        page_size: int = 1000,
    ) -> OperationsDeltaPage:
        """Fetch /operations delta or baseline, resetting cursor and resyncing once on HTTP 410."""
        purpose = RequestPurpose.DELTA_FETCH if since is not None else RequestPurpose.BASELINE_FETCH
        try:
            return await self._do_operations_request(
                stations=stations,
                carriers_include=carriers_include,
                since=since,
                page=page,
                page_size=page_size,
                purpose=purpose,
            )
        except CursorExpiredError:
            logger.warning(
                "Received HTTP 410 Gone for since cursor; resetting cursor and fetching baseline"
            )
            if self._storage is not None:
                self._storage.delete_poller_state(_LAST_DATA_VERSION_KEY)
            return await self._do_operations_request(
                stations=stations,
                carriers_include=carriers_include,
                since=None,
                page=1,
                page_size=page_size,
                purpose=RequestPurpose.BASELINE_FETCH,
            )

    async def fetch_daily_statistics(self, operating_date: date) -> DailyNetworkStats | None:
        """Fetch optional daily network status statistics from /operations/statistics."""
        try:
            response = await self._http.get(
                "/operations/statistics",
                purpose=RequestPurpose.STATISTICS,
                params={"date": operating_date.isoformat()},
            )
            payload = response.json()
            return parse_statistics_response(payload, fallback_date=operating_date)
        except (QuotaExhaustedError, PlkHttpError, ApiContractError, ValueError) as exc:
            logger.warning(
                "Optional daily statistics fetch skipped or failed",
                extra={"operating_date": operating_date.isoformat(), "error": type(exc).__name__},
            )
            return None

    async def fetch_schedules(
        self,
        operating_date: date,
        stations: list[str],
        carriers_include: list[str] | None = None,
    ) -> list[ScheduleTrainMeta]:
        """Fetch train numbers, names, and carriers from /api/v1/schedules (best-effort)."""
        params: dict[str, Any] = {
            "dateFrom": (operating_date - timedelta(days=1)).isoformat(),
            "dateTo": operating_date.isoformat(),
            "fullRoute": "true",
            "dictionaries": "true",
            "withCompositions": "false",
        }
        if stations:
            params["stations"] = ",".join(stations)
        if carriers_include:
            params["carriersInclude"] = ",".join(carriers_include)
        try:
            response = await self._http.get(
                "/schedules",
                purpose=RequestPurpose.BASELINE_FETCH,
                params=params,
            )
            payload = response.json()
            return parse_schedules_response(payload)
        except (QuotaExhaustedError, PlkHttpError, ApiContractError, ValueError) as exc:
            logger.warning(
                "Optional schedule metadata fetch skipped or failed",
                extra={"operating_date": operating_date.isoformat(), "error": type(exc).__name__},
            )
            return []


class MockPlkApiClient:
    """Keyless offline TrainDataProvider reading anonymized fixtures/ JSON files."""

    def __init__(
        self,
        fixtures_dir: Path,
        *,
        tracked_routes: list[TrackedRouteConfig] | None = None,
        scenario: str = "delayed",
        operating_date: date | None = None,
        reference_now_local: datetime | None = None,
    ) -> None:
        self._fixtures_dir = fixtures_dir
        self._tracked_routes = tracked_routes or []
        self._scenario = scenario
        self._operating_date = operating_date
        self._reference_now_local = reference_now_local
        self._version_calls = 0

    def _read_json(self, filename: str) -> Any:
        path = self._fixtures_dir / filename
        return json.loads(path.read_text(encoding="utf-8"))

    async def check_data_version(self) -> DataVersionResult:
        """Alternate between v1 and v2 data-version fixtures deterministically."""
        self._version_calls += 1
        filename = (
            "data_version_v1.json" if self._version_calls % 2 == 1 else "data_version_v2.json"
        )
        return parse_data_version_response(self._read_json(filename))

    async def fetch_operations(
        self,
        stations: list[str],
        carriers_include: list[str] | None = None,
        since: str | None = None,
        page: int = 1,
        page_size: int = 1000,
    ) -> OperationsDeltaPage:
        """Load operations fixture matching scenario and optional since cursor."""
        del carriers_include, page, page_size
        if since is None:
            filename = (
                "operations_delayed.json"
                if self._scenario == "delayed"
                else "operations_normal.json"
            )
        elif self._scenario == "empty":
            filename = "operations_empty_delta.json"
        else:
            filename = "operations_delayed.json"

        station_filter = set(stations) if stations else None
        parsed = parse_operations_response(
            self._read_json(filename),
            tracked_routes=self._tracked_routes,
            station_filter=station_filter,
        )
        if self._operating_date is None and self._reference_now_local is None:
            return parsed

        def _shift_dt(dt: datetime | None, delta: timedelta) -> datetime | None:
            return dt + delta if dt is not None else None

        target_date = (
            self._operating_date
            if self._operating_date is not None
            else (
                self._reference_now_local.date() if self._reference_now_local is not None else None
            )
        )
        anchor_local = datetime(2026, 12, 17, 8, 45, 0)
        ref_naive = (
            self._reference_now_local.replace(tzinfo=None, second=0, microsecond=0)
            if self._reference_now_local is not None
            else None
        )

        updated_ops: list[TrainOperationRecord] = []
        for op in parsed.operations:
            if ref_naive is not None:
                delta = ref_naive - anchor_local
                op_date = target_date or ref_naive.date()
            else:
                assert target_date is not None
                delta = timedelta(days=(target_date - op.operating_date).days)
                op_date = target_date
            updated_ops.append(
                op.model_copy(
                    update={
                        "operating_date": op_date,
                        "planned_arrival_local": _shift_dt(op.planned_arrival_local, delta),
                        "actual_arrival_local": _shift_dt(op.actual_arrival_local, delta),
                        "planned_departure_local": _shift_dt(op.planned_departure_local, delta),
                        "actual_departure_local": _shift_dt(op.actual_departure_local, delta),
                    }
                )
            )
        return parsed.model_copy(update={"operations": updated_ops})

    async def fetch_daily_statistics(self, operating_date: date) -> DailyNetworkStats | None:
        """Load anonymized daily statistics fixture."""
        parsed = parse_statistics_response(
            self._read_json("operations_statistics.json"),
            fallback_date=operating_date,
        )
        if parsed is None or self._operating_date is None:
            return parsed
        return parsed.model_copy(update={"operating_date": operating_date})

    async def fetch_schedules(
        self,
        operating_date: date,
        stations: list[str],
        carriers_include: list[str] | None = None,
    ) -> list[ScheduleTrainMeta]:
        """Offline fixture client does not need separate /schedules enrichment."""
        del operating_date, stations, carriers_include
        return []
