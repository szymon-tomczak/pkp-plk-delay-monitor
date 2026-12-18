"""Typed domain models for PKP PLK Train Delay & Punctuality Monitor."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class TrainStatus(StrEnum):
    """Normalized operational status of a train run."""

    SCHEDULED = "Scheduled"
    RUNNING = "Running"
    COMPLETED = "Completed"
    CANCELLED = "Cancelled"


class AlertType(StrEnum):
    """Alert classification persisted in sent_alerts."""

    DELAY = "delay"
    CANCELLATION = "cancellation"


class DataVersionResult(BaseModel):
    """Normalized response from GET /api/v1/data-version."""

    model_config = ConfigDict(frozen=True)

    data_version: str
    generated_at: datetime | None = None
    schedules_version: str | None = None
    operations_version: str | None = None


class ScheduleTrainMeta(BaseModel):
    """Cached train metadata from GET /api/v1/schedules keyed by (schedule_id, order_id)."""

    model_config = ConfigDict(frozen=True)

    schedule_id: str
    order_id: str
    train_number: str
    train_name: str | None = None
    carrier_code: str | None = None
    commercial_category: str | None = None
    origin_station: str | None = None
    destination_station: str | None = None


class TrainOperationRecord(BaseModel):
    """Normalized train operation DTO from /operations."""

    model_config = ConfigDict(frozen=True)

    schedule_id: str | None = None
    order_id: str | None = None
    operating_date: date
    train_number: str
    train_name: str | None = None
    carrier_code: str | None = None
    station_id: str
    station_name: str
    planned_arrival_local: datetime | None = None
    actual_arrival_local: datetime | None = None
    arrival_delay_minutes: int = Field(default=0, ge=-120)
    planned_departure_local: datetime | None = None
    actual_departure_local: datetime | None = None
    departure_delay_minutes: int = Field(default=0, ge=-120)
    status: TrainStatus = TrainStatus.SCHEDULED
    is_cancelled: bool = False


class OperationsDeltaPage(BaseModel):
    """Normalized page from GET /api/v1/operations."""

    model_config = ConfigDict(frozen=True)

    data_version: str
    generated_at: datetime | None = None
    operations: list[TrainOperationRecord] = Field(default_factory=list)
    removed_trains: list[str] = Field(default_factory=list)
    page: int = Field(default=1, ge=1)
    has_next_page: bool = False


class DailyNetworkStats(BaseModel):
    """Daily network statistics DTO from /api/v1/operations/statistics."""

    model_config = ConfigDict(frozen=True)

    operating_date: date
    total_trains: int = Field(ge=0)
    on_time_count: int = Field(default=0, ge=0)
    delayed_count: int = Field(default=0, ge=0)
    cancelled_count: int = Field(default=0, ge=0)
    not_started_count: int | None = Field(default=None, ge=0)
    in_progress_count: int | None = Field(default=None, ge=0)
    completed_count: int | None = Field(default=None, ge=0)
    partial_cancelled_count: int | None = Field(default=None, ge=0)


class TrainSnapshot(BaseModel):
    """Persisted delay observation for a tracked route and train course."""

    model_config = ConfigDict(frozen=True)

    route_key: str
    train_number: str
    train_name: str | None = None
    carrier_code: str | None = None
    station_id: str
    station_name: str
    operating_date: str
    schedule_id: str | None = None
    order_id: str | None = None
    data_version: str
    train_status: TrainStatus
    planned_arrival: str | None = None
    actual_arrival: str | None = None
    arrival_delay_minutes: int = Field(default=0, ge=-120)
    planned_departure: str | None = None
    actual_departure: str | None = None
    departure_delay_minutes: int = Field(default=0, ge=-120)
    effective_delay_minutes: int
    recorded_at: str


class AlertEvent(BaseModel):
    """Triggered alert event emitted to console and optional webhook."""

    model_config = ConfigDict(frozen=True)

    route_key: str
    course_key: str = ""
    train_number: str
    station_name: str
    operating_date: str
    alert_type: AlertType
    threshold_minutes: int
    observed_delay_minutes: int
    dedup_key: str
    cooldown_until: str
    sent_at: str


class QuotaStatus(BaseModel):
    """Dual-window quota consumption snapshot."""

    model_config = ConfigDict(frozen=True)

    hour_window_key: str
    day_window_key: str
    hourly_used: int = Field(ge=0)
    hourly_cap: int = Field(ge=1)
    daily_used: int = Field(ge=0)
    daily_cap: int = Field(ge=1)
    retry_reserve_remaining: int = Field(ge=0)
    delta_fetches_today: int = Field(default=0, ge=0)


class RouteDelaySummary(BaseModel):
    """Per-route delay summary used in daily statistics."""

    model_config = ConfigDict(frozen=True)

    route_key: str
    train_number: str
    station_name: str
    max_delay_minutes: int
    mean_delay_minutes: float
    cancelled_count: int = Field(default=0, ge=0)


class DailyStats(BaseModel):
    """Aggregated daily punctuality report for stats.json."""

    model_config = ConfigDict(frozen=True)

    operating_date: str
    total_runs: int = Field(ge=0)
    on_time_runs: int = Field(ge=0)
    delayed_runs: int = Field(ge=0)
    cancelled_runs: int = Field(ge=0)
    punctuality_percent: float = Field(ge=0.0, le=100.0)
    mean_delay_minutes: float
    max_delay_minutes: int
    quota_used_today: int = Field(ge=0)
    quota_cap_daily: int = Field(ge=1)
    top_delayed_routes: list[RouteDelaySummary] = Field(default_factory=list)
    network_stats: DailyNetworkStats | None = None
    generated_at_utc: str
