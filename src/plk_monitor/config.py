"""Configuration loader with precedence: CLI > Env/.env > config.yaml > Defaults."""

from __future__ import annotations

import math
import os
import re
import sys
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from plk_monitor.ssrf import validate_url_static

DEFAULT_LIVE_DATABASE_URL = "sqlite:///./data/monitor_live.db"
DEFAULT_DEMO_DATABASE_URL = "sqlite:///./data/monitor_demo.db"

_ROUTE_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,32}\Z", re.ASCII)
_TRAIN_NUMBER_RE = re.compile(r"\A(?=\S)[A-Za-z0-9 _-]{1,24}\Z", re.ASCII)
_STATION_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,32}\Z", re.ASCII)
_SCHEDULE_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z", re.ASCII)
_ORDER_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,16}\Z", re.ASCII)
_SCHEDULE_TIME_RE = re.compile(r"\A([01][0-9]|2[0-3]):[0-5][0-9]\Z", re.ASCII)

_PLACEHOLDER_KEYS = frozenset(
    {
        "changeme",
        "your_api_key_here",
        "replace_me",
        "demo",
        "test",
    }
)


class TrackedRouteConfig(BaseModel):
    """Validated tracked route entry from config.yaml."""

    model_config = ConfigDict(extra="forbid")

    route_id: str
    train_number: str
    carrier_code: str | None = None
    station_id: str
    station_name: str = Field(min_length=1, max_length=128)
    schedule_id: str | None = None
    order_id: str | None = None

    @field_validator("route_id")
    @classmethod
    def _validate_route_id(cls, value: str) -> str:
        if not _ROUTE_ID_RE.fullmatch(value):
            raise ValueError("route_id must match [A-Za-z0-9_-]{1,32}")
        return value

    @field_validator("train_number")
    @classmethod
    def _validate_train_number(cls, value: str) -> str:
        stripped = value.strip(" ")
        if not _TRAIN_NUMBER_RE.fullmatch(stripped):
            raise ValueError("train_number must match [A-Za-z0-9 _-]{1,24} without control chars")
        return stripped

    @field_validator("station_id")
    @classmethod
    def _validate_station_id(cls, value: str) -> str:
        if not _STATION_ID_RE.fullmatch(value):
            raise ValueError("station_id must match [A-Za-z0-9_-]{1,32}")
        return value

    @field_validator("schedule_id")
    @classmethod
    def _validate_schedule_id(cls, value: str | None) -> str | None:
        if value is not None and not _SCHEDULE_ID_RE.fullmatch(value):
            raise ValueError("schedule_id must match [A-Za-z0-9_-]{1,64}")
        return value

    @field_validator("order_id")
    @classmethod
    def _validate_order_id(cls, value: str | None) -> str | None:
        if value is not None and not _ORDER_ID_RE.fullmatch(value):
            raise ValueError("order_id must match [A-Za-z0-9_-]{1,16}")
        return value


class _AppYamlSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezone: str | None = None
    quota_timezone: str | None = None
    demo_mode: bool | None = None
    fixtures_dir: str | None = None


class _PlkApiYamlSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str | None = None
    auth_header: str | None = None
    rate_limit_per_hour: int | None = None
    rate_limit_per_day: int | None = None
    safety_margin_percent: int | None = None
    connect_timeout_seconds: float | None = None
    read_timeout_seconds: float | None = None
    max_retries: int | None = None
    retry_backoff_base_seconds: float | None = None
    retry_backoff_cap_seconds: float | None = None
    retry_after_max_seconds: int | None = None


class _PollingYamlSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    peak_window_start_hour: int | None = None
    peak_window_end_hour: int | None = None
    peak_interval_seconds: int | None = None
    idle_interval_seconds: int | None = None
    cache_ttl_seconds: int | None = None
    churn_switch_threshold: float | None = None
    delta_reserve_floor: int | None = None
    retry_reserve_daily: int | None = None


class _AlertsYamlSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delay_threshold_minutes: int | None = None
    cooldown_minutes: int | None = None
    alert_on_cancellation: bool | None = None


class _DailyReportYamlSection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    output_dir: str | None = None
    schedule_time: str | None = None
    on_time_threshold_minutes: int | None = None


class YamlConfigSchema(BaseModel):
    """Strict schema for config.yaml with extra='forbid'."""

    model_config = ConfigDict(extra="forbid")

    app: _AppYamlSection = Field(default_factory=_AppYamlSection)
    plk_api: _PlkApiYamlSection = Field(default_factory=_PlkApiYamlSection)
    polling: _PollingYamlSection = Field(default_factory=_PollingYamlSection)
    alerts: _AlertsYamlSection = Field(default_factory=_AlertsYamlSection)
    daily_report: _DailyReportYamlSection = Field(default_factory=_DailyReportYamlSection)
    tracked_routes: list[TrackedRouteConfig] = Field(default_factory=list)

    def to_flat_settings_dict(self) -> dict[str, Any]:
        """Flatten nested YAML sections into Settings field names."""
        raw: dict[str, Any] = {
            "TIMEZONE": self.app.timezone,
            "QUOTA_TIMEZONE": self.app.quota_timezone,
            "DEMO_MODE": self.app.demo_mode,
            "FIXTURES_DIR": self.app.fixtures_dir,
            "PLK_API_BASE_URL": self.plk_api.base_url,
            "PLK_API_AUTH_HEADER": self.plk_api.auth_header,
            "PLK_RATE_LIMIT_PER_HOUR": self.plk_api.rate_limit_per_hour,
            "PLK_RATE_LIMIT_PER_DAY": self.plk_api.rate_limit_per_day,
            "PLK_SAFETY_MARGIN_PERCENT": self.plk_api.safety_margin_percent,
            "HTTP_CONNECT_TIMEOUT_SECONDS": self.plk_api.connect_timeout_seconds,
            "HTTP_READ_TIMEOUT_SECONDS": self.plk_api.read_timeout_seconds,
            "MAX_RETRIES": self.plk_api.max_retries,
            "RETRY_BACKOFF_BASE_SECONDS": self.plk_api.retry_backoff_base_seconds,
            "RETRY_BACKOFF_CAP_SECONDS": self.plk_api.retry_backoff_cap_seconds,
            "RETRY_AFTER_MAX_SECONDS": self.plk_api.retry_after_max_seconds,
            "PEAK_WINDOW_START_HOUR": self.polling.peak_window_start_hour,
            "PEAK_WINDOW_END_HOUR": self.polling.peak_window_end_hour,
            "POLL_INTERVAL_PEAK_SECONDS": self.polling.peak_interval_seconds,
            "POLL_INTERVAL_IDLE_SECONDS": self.polling.idle_interval_seconds,
            "CACHE_TTL_SECONDS": self.polling.cache_ttl_seconds,
            "CHURN_SWITCH_THRESHOLD": self.polling.churn_switch_threshold,
            "DELTA_RESERVE_FLOOR": self.polling.delta_reserve_floor,
            "RETRY_RESERVE_DAILY": self.polling.retry_reserve_daily,
            "ALERT_DELAY_THRESHOLD_MINUTES": self.alerts.delay_threshold_minutes,
            "ALERT_COOLDOWN_MINUTES": self.alerts.cooldown_minutes,
            "ALERT_ON_CANCELLATION": self.alerts.alert_on_cancellation,
            "DAILY_STATS_OUTPUT_DIR": self.daily_report.output_dir,
            "DAILY_STATS_SCHEDULE_TIME": self.daily_report.schedule_time,
            "DAILY_ON_TIME_THRESHOLD_MINUTES": self.daily_report.on_time_threshold_minutes,
        }
        flat = {k: v for k, v in raw.items() if v is not None}
        if self.tracked_routes:
            flat["tracked_routes"] = [r.model_dump() for r in self.tracked_routes]
        return flat


class _YamlSettingsSource(PydanticBaseSettingsSource):
    """Pydantic settings source reading from a validated YAML file."""

    def __init__(self, settings_cls: type[BaseSettings], yaml_data: dict[str, Any]) -> None:
        super().__init__(settings_cls)
        self._yaml_data = yaml_data

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        value = self._yaml_data.get(field_name)
        return value, field_name, False

    def __call__(self) -> dict[str, Any]:
        return dict(self._yaml_data)


class Settings(BaseSettings):
    """Application settings with strict validation and secret protection."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        case_sensitive=False,
    )

    # Mode & paths
    DEMO_MODE: bool = False
    CONFIG_FILE: Path = Path("./config.yaml")
    FIXTURES_DIR: Path = Path("./fixtures")

    # PKP PLK API
    PLK_API_BASE_URL: AnyHttpUrl = AnyHttpUrl("https://pdp-api.plk-sa.pl/api/v1")
    PLK_API_KEY: SecretStr = SecretStr("")
    PLK_API_AUTH_HEADER: Literal["X-API-Key", "Authorization", "Ocp-Apim-Subscription-Key"] = (
        "X-API-Key"
    )

    # Dual-window quota & polling
    PLK_RATE_LIMIT_PER_HOUR: int = Field(default=100, ge=1, le=10000)
    PLK_RATE_LIMIT_PER_DAY: int = Field(default=1000, ge=1, le=100000)
    PLK_SAFETY_MARGIN_PERCENT: int = Field(default=10, ge=0, le=50)
    QUOTA_TIMEZONE: str = "UTC"
    PEAK_WINDOW_START_HOUR: int = Field(default=6, ge=0, le=23)
    PEAK_WINDOW_END_HOUR: int = Field(default=22, ge=0, le=23)
    TIMEZONE: str = "Europe/Warsaw"
    POLL_INTERVAL_PEAK_SECONDS: int = Field(default=90, ge=30, le=3600)
    POLL_INTERVAL_IDLE_SECONDS: int = Field(default=300, ge=60, le=86400)
    CACHE_TTL_SECONDS: int = Field(default=60, ge=10, le=3600)
    CHURN_SWITCH_THRESHOLD: float = Field(default=0.50, ge=0.0, le=1.0)
    DELTA_RESERVE_FLOOR: int = Field(default=15, ge=0, le=500)
    RETRY_RESERVE_DAILY: int = Field(default=44, ge=0, le=1000)

    # HTTP resilience
    HTTP_CONNECT_TIMEOUT_SECONDS: float = Field(default=5.0, ge=1.0, le=30.0)
    HTTP_READ_TIMEOUT_SECONDS: float = Field(default=10.0, ge=1.0, le=60.0)
    MAX_RETRIES: int = Field(default=2, ge=0, le=5)
    RETRY_BACKOFF_BASE_SECONDS: float = Field(default=2.0, ge=0.5, le=30.0)
    RETRY_BACKOFF_CAP_SECONDS: float = Field(default=60.0, ge=5.0, le=300.0)
    RETRY_AFTER_MAX_SECONDS: int = Field(default=900, ge=60, le=3600)

    # Alerts, storage, logging, HTTP API
    ALERT_DELAY_THRESHOLD_MINUTES: int = Field(default=15, ge=1, le=720)
    ALERT_COOLDOWN_MINUTES: int = Field(default=60, ge=5, le=1440)
    ALERT_ON_CANCELLATION: bool = True
    ALERT_WEBHOOK_URL: SecretStr | None = None
    DATABASE_URL: str = DEFAULT_LIVE_DATABASE_URL
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    LOG_FORMAT: Literal["json", "console"] = "json"
    API_HOST: str = "127.0.0.1"
    API_PORT: int = Field(default=8000, ge=1024, le=65535)
    API_DOCS_ENABLED: bool = False

    # Daily stats
    DAILY_STATS_OUTPUT_DIR: Path = Path("./output/daily_stats")
    DAILY_STATS_SCHEDULE_TIME: str = "23:15"
    DAILY_ON_TIME_THRESHOLD_MINUTES: int = Field(default=5, ge=0, le=120)

    # Tracked routes from config.yaml
    tracked_routes: list[TrackedRouteConfig] = Field(default_factory=list)

    @property
    def effective_hourly_cap(self) -> int:
        """Effective hourly cap after subtracting safety margin."""
        return math.floor(
            self.PLK_RATE_LIMIT_PER_HOUR * (100 - self.PLK_SAFETY_MARGIN_PERCENT) / 100
        )

    @property
    def effective_daily_cap(self) -> int:
        """Effective daily cap after subtracting safety margin."""
        return math.floor(
            self.PLK_RATE_LIMIT_PER_DAY * (100 - self.PLK_SAFETY_MARGIN_PERCENT) / 100
        )

    @field_validator("ALERT_WEBHOOK_URL", mode="before")
    @classmethod
    def _normalize_webhook_url(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, SecretStr):
            raw = value.get_secret_value().strip()
            return None if not raw else SecretStr(raw)
        if isinstance(value, str):
            raw = value.strip()
            return raw if raw else None
        return value

    @field_validator("ALERT_WEBHOOK_URL")
    @classmethod
    def _validate_webhook_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value()
        validate_url_static(
            raw,
            allowed_schemes=frozenset({"https"}),
            allowed_ports=frozenset({443}),
        )
        return value

    @field_validator("TIMEZONE", "QUOTA_TIMEZONE")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid IANA timezone: {value}") from exc
        return value

    @field_validator("DAILY_STATS_SCHEDULE_TIME")
    @classmethod
    def _validate_schedule_time(cls, value: str) -> str:
        if not _SCHEDULE_TIME_RE.fullmatch(value):
            raise ValueError("DAILY_STATS_SCHEDULE_TIME must match HH:MM (00:00..23:59)")
        return value

    @field_validator("DATABASE_URL")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        if not (value.startswith("sqlite:///") or value.startswith("postgresql+psycopg://")):
            raise ValueError("DATABASE_URL must start with sqlite:/// or postgresql+psycopg://")
        return value

    @field_validator("CONFIG_FILE")
    @classmethod
    def _validate_config_file(cls, value: Path) -> Path:
        if value.suffix.lower() not in {".yaml", ".yml"}:
            raise ValueError("CONFIG_FILE must have a .yaml or .yml extension")
        if not value.exists():
            raise ValueError(f"CONFIG_FILE does not exist: {value}")
        return value

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> Settings:
        if "DATABASE_URL" not in self.model_fields_set:
            self.DATABASE_URL = (
                DEFAULT_DEMO_DATABASE_URL if self.DEMO_MODE else DEFAULT_LIVE_DATABASE_URL
            )
        if not self.DEMO_MODE:
            validate_url_static(str(self.PLK_API_BASE_URL), allowed_schemes=frozenset({"https"}))
        if self.PLK_RATE_LIMIT_PER_DAY < self.PLK_RATE_LIMIT_PER_HOUR:
            raise ValueError("PLK_RATE_LIMIT_PER_DAY must be >= PLK_RATE_LIMIT_PER_HOUR")
        if self.effective_hourly_cap < 1 or self.effective_daily_cap < 1:
            raise ValueError("Effective hourly and daily quota caps must be >= 1")
        if self.POLL_INTERVAL_IDLE_SECONDS < self.POLL_INTERVAL_PEAK_SECONDS:
            raise ValueError("POLL_INTERVAL_IDLE_SECONDS must be >= POLL_INTERVAL_PEAK_SECONDS")
        if self.RETRY_BACKOFF_CAP_SECONDS < self.RETRY_BACKOFF_BASE_SECONDS:
            raise ValueError("RETRY_BACKOFF_CAP_SECONDS must be >= RETRY_BACKOFF_BASE_SECONDS")
        if self.PEAK_WINDOW_END_HOUR == self.PEAK_WINDOW_START_HOUR:
            raise ValueError("PEAK_WINDOW_END_HOUR must differ from PEAK_WINDOW_START_HOUR")
        if self.DEMO_MODE and not self.FIXTURES_DIR.exists():
            raise ValueError(f"FIXTURES_DIR does not exist in DEMO_MODE: {self.FIXTURES_DIR}")
        return self


def _load_yaml_dict(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        raise ValueError(f"Configuration file not found: {config_path}")
    if config_path.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError(f"Configuration file must be .yaml or .yml: {config_path}")
    raw_text = config_path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw_text)
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise ValueError("config.yaml root must be a YAML mapping")
    validated = YamlConfigSchema.model_validate(loaded)
    return validated.to_flat_settings_dict()


def load_settings(
    cli_overrides: dict[str, Any] | None = None,
    *,
    env_file: Path | str | None = ".env",
) -> Settings:
    """Load Settings with precedence: CLI > Env/.env > config.yaml > Defaults."""
    overrides = {k: v for k, v in (cli_overrides or {}).items() if v is not None}

    # Resolve CONFIG_FILE path according to CLI > Env > .env > default
    raw_config_path: Path | str | None = overrides.get("CONFIG_FILE")
    if raw_config_path is None:
        raw_config_path = os.environ.get("CONFIG_FILE")
    if raw_config_path is None and env_file is not None:
        env_path = Path(env_file)
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                if stripped.lower().startswith("export "):
                    stripped = stripped[7:].strip()
                key, val = stripped.split("=", 1)
                if key.strip().upper() == "CONFIG_FILE":
                    val_stripped = val.strip()
                    raw_val = (
                        val_stripped
                        if val_stripped.startswith(('"', "'"))
                        else val_stripped.split("#", 1)[0].strip()
                    )
                    raw_config_path = raw_val.strip('"').strip("'")
                    break
    config_path = Path(raw_config_path) if raw_config_path is not None else Path("./config.yaml")
    overrides.setdefault("CONFIG_FILE", config_path)

    yaml_data = _load_yaml_dict(config_path)

    class _ConfiguredSettings(Settings):
        model_config = SettingsConfigDict(
            env_file=env_file,
            env_file_encoding="utf-8",
            extra="forbid",
            case_sensitive=False,
        )

        @classmethod
        def settings_customise_sources(
            cls,
            settings_cls: type[BaseSettings],
            init_settings: PydanticBaseSettingsSource,
            env_settings: PydanticBaseSettingsSource,
            dotenv_settings: PydanticBaseSettingsSource,
            file_secret_settings: PydanticBaseSettingsSource,
        ) -> tuple[PydanticBaseSettingsSource, ...]:
            return (
                init_settings,
                env_settings,
                dotenv_settings,
                _YamlSettingsSource(settings_cls, yaml_data),
                file_secret_settings,
            )

    return _ConfiguredSettings(**overrides)


def validate_runtime_secrets(settings: Settings) -> None:
    """Fail fast with exit code 2 when DEMO_MODE=false and PLK_API_KEY is missing/placeholder."""
    if settings.DEMO_MODE:
        return
    raw_key = settings.PLK_API_KEY.get_secret_value().strip()
    if not raw_key or len(raw_key) < 16 or raw_key.lower() in _PLACEHOLDER_KEYS:
        print(
            "Configuration error: PLK_API_KEY is required in live mode (DEMO_MODE=false), "
            "must be at least 16 characters, and cannot be a placeholder value.",
            file=sys.stderr,
        )
        sys.exit(2)
