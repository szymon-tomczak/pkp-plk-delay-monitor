"""Alert evaluation, persistent cooldown deduplication, and SSRF-guarded webhook dispatch."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from pydantic import SecretStr

from plk_monitor.config import Settings
from plk_monitor.http_client import create_strict_ssl_context
from plk_monitor.models import AlertEvent, AlertType, TrainSnapshot, TrainStatus
from plk_monitor.ssrf import (
    GetAddrInfoFn,
    SsrfBlockedError,
    ValidatedTarget,
    resolve_and_pin_url,
    validate_outbound_url,
    validate_url_static,
)
from plk_monitor.storage import StorageProtocol

logger = logging.getLogger(__name__)


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(tz=UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_utc_iso(dt: datetime) -> str:
    return _ensure_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_secret_url(webhook_url: SecretStr | str | None) -> SecretStr | None:
    if webhook_url is None:
        return None
    if isinstance(webhook_url, SecretStr):
        raw = webhook_url.get_secret_value().strip()
        return SecretStr(raw) if raw else None
    raw = webhook_url.strip()
    return SecretStr(raw) if raw else None


@dataclass(frozen=True, slots=True)
class AlertDeliveryResult:
    """Outcome of evaluating and dispatching a single triggered alert."""

    event: AlertEvent
    channel: Literal["console", "webhook"]
    delivery_status: Literal["sent", "failed"]
    error: str | None = None


class AlertEngine:
    """Evaluates delay/cancellation thresholds with persistent cooldown deduplication."""

    def __init__(
        self,
        storage: StorageProtocol | None = None,
        *,
        delay_threshold_minutes: int = 15,
        cooldown_minutes: int = 60,
        alert_on_cancellation: bool = True,
        webhook_url: SecretStr | str | None = None,
        now_fn: Callable[[], datetime] | None = None,
        getaddrinfo_fn: GetAddrInfoFn | None = None,
        http_client: httpx.AsyncClient | None = None,
        webhook_timeout_seconds: float = 5.0,
    ) -> None:
        if delay_threshold_minutes < 1:
            raise ValueError("delay_threshold_minutes must be >= 1")
        if cooldown_minutes < 1:
            raise ValueError("cooldown_minutes must be >= 1")

        self._storage = storage
        self._delay_threshold_minutes = delay_threshold_minutes
        self._cooldown_minutes = cooldown_minutes
        self._alert_on_cancellation = alert_on_cancellation
        self._webhook_url = _extract_secret_url(webhook_url)
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))
        self._getaddrinfo_fn = getaddrinfo_fn
        self._http_client = http_client
        self._webhook_timeout_seconds = webhook_timeout_seconds
        self._memory_cooldowns: dict[tuple[str, str, str, AlertType], datetime] = {}

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        storage: StorageProtocol | None = None,
        *,
        now_fn: Callable[[], datetime] | None = None,
        getaddrinfo_fn: GetAddrInfoFn | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> AlertEngine:
        """Construct an AlertEngine configured from validated Settings."""
        return cls(
            storage=storage,
            delay_threshold_minutes=settings.ALERT_DELAY_THRESHOLD_MINUTES,
            cooldown_minutes=settings.ALERT_COOLDOWN_MINUTES,
            alert_on_cancellation=settings.ALERT_ON_CANCELLATION,
            webhook_url=settings.ALERT_WEBHOOK_URL,
            now_fn=now_fn,
            getaddrinfo_fn=getaddrinfo_fn,
            http_client=http_client,
        )

    def _classify_snapshot(self, snapshot: TrainSnapshot) -> AlertType | None:
        if self._alert_on_cancellation and snapshot.train_status == TrainStatus.CANCELLED:
            return AlertType.CANCELLATION
        if snapshot.effective_delay_minutes >= self._delay_threshold_minutes:
            return AlertType.DELAY
        return None

    @staticmethod
    def _course_key(snapshot: TrainSnapshot) -> str:
        if snapshot.schedule_id or snapshot.order_id:
            return f"{snapshot.schedule_id or ''}:{snapshot.order_id or ''}"
        return snapshot.train_number.strip()

    def _has_active_cooldown(
        self,
        route_key: str,
        operating_date: str,
        course_key: str,
        alert_type: AlertType,
        now_utc: datetime,
    ) -> bool:
        now_iso = _format_utc_iso(now_utc)
        if self._storage is not None:
            return self._storage.has_active_alert_cooldown(
                route_key,
                operating_date,
                alert_type,
                now_iso,
                course_key=course_key,
            )
        key = (route_key, operating_date, course_key, alert_type)
        cooldown_until = self._memory_cooldowns.get(key)
        if cooldown_until is None:
            return False
        if cooldown_until > now_utc:
            return True
        del self._memory_cooldowns[key]
        return False

    def _record_cooldown(
        self,
        event: AlertEvent,
        cooldown_until_dt: datetime,
        *,
        channel: Literal["console", "webhook"],
        delivery_status: Literal["sent", "failed"],
    ) -> None:
        if self._storage is not None:
            self._storage.record_sent_alert(
                event,
                channel=channel,
                delivery_status=delivery_status,
            )
        else:
            key = (event.route_key, event.operating_date, event.course_key, event.alert_type)
            self._memory_cooldowns[key] = cooldown_until_dt

    def evaluate_snapshot(
        self,
        snapshot: TrainSnapshot,
        *,
        now_utc: datetime | None = None,
    ) -> AlertEvent | None:
        """Return an AlertEvent if snapshot breaches thresholds and is outside cooldown."""
        alert_type = self._classify_snapshot(snapshot)
        if alert_type is None:
            return None

        course_key = self._course_key(snapshot)
        current_utc = _ensure_utc(now_utc if now_utc is not None else self._now_fn())
        if self._has_active_cooldown(
            snapshot.route_key,
            snapshot.operating_date,
            course_key,
            alert_type,
            current_utc,
        ):
            return None

        now_iso = _format_utc_iso(current_utc)
        cooldown_dt = current_utc + timedelta(minutes=self._cooldown_minutes)
        cooldown_iso = _format_utc_iso(cooldown_dt)
        threshold = 0 if alert_type == AlertType.CANCELLATION else self._delay_threshold_minutes
        dedup_key = (
            f"{snapshot.route_key}:{snapshot.operating_date}:{course_key}:"
            f"{alert_type.value}:{now_iso}"
        )

        return AlertEvent(
            route_key=snapshot.route_key,
            course_key=course_key,
            train_number=snapshot.train_number,
            station_name=snapshot.station_name,
            operating_date=snapshot.operating_date,
            alert_type=alert_type,
            threshold_minutes=threshold,
            observed_delay_minutes=snapshot.effective_delay_minutes,
            dedup_key=dedup_key,
            cooldown_until=cooldown_iso,
            sent_at=now_iso,
        )

    async def send_webhook(
        self,
        event: AlertEvent,
        *,
        webhook_url: SecretStr | str | None = None,
    ) -> ValidatedTarget:
        """Validate, DNS-pin, and POST an AlertEvent to an HTTPS webhook without redirects."""
        secret = _extract_secret_url(webhook_url) if webhook_url is not None else self._webhook_url
        if secret is None:
            raise SsrfBlockedError("Webhook URL is not configured")

        target = resolve_and_pin_url(
            secret.get_secret_value(),
            allowed_schemes=frozenset({"https"}),
            allowed_ports=frozenset({443}),
            getaddrinfo_fn=self._getaddrinfo_fn,
        )
        headers = {
            "Host": target.host_header,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload = event.model_dump(mode="json")

        if self._http_client is not None:
            response = await self._http_client.post(
                target.pinned_url,
                headers=headers,
                json=payload,
                extensions={"sni_hostname": target.sni_hostname},
                follow_redirects=False,
            )
        else:
            async with httpx.AsyncClient(
                verify=create_strict_ssl_context(),
                follow_redirects=False,
                timeout=self._webhook_timeout_seconds,
            ) as client:
                response = await client.post(
                    target.pinned_url,
                    headers=headers,
                    json=payload,
                    extensions={"sni_hostname": target.sni_hostname},
                )

        if 300 <= response.status_code < 400:
            raise SsrfBlockedError(
                f"Webhook HTTP {response.status_code} redirect rejected by SSRF guard"
            )
        if response.status_code < 200 or response.status_code >= 300:
            raise httpx.HTTPStatusError(
                f"Webhook returned HTTP {response.status_code}",
                request=response.request,
                response=response,
            )
        return target

    async def process_snapshot(
        self,
        snapshot: TrainSnapshot,
        *,
        now_utc: datetime | None = None,
    ) -> AlertDeliveryResult | None:
        """Evaluate snapshot, emit console/webhook alert if due, and persist cooldown."""
        current_utc = _ensure_utc(now_utc if now_utc is not None else self._now_fn())
        event = self.evaluate_snapshot(snapshot, now_utc=current_utc)
        if event is None:
            return None

        cooldown_dt = current_utc + timedelta(minutes=self._cooldown_minutes)
        logger.warning(
            "Train alert triggered",
            extra={
                "route_key": event.route_key,
                "train_number": event.train_number,
                "alert_type": event.alert_type.value,
                "observed_delay_minutes": event.observed_delay_minutes,
                "threshold_minutes": event.threshold_minutes,
                "operating_date": event.operating_date,
                "cooldown_until": event.cooldown_until,
            },
        )

        channel: Literal["console", "webhook"] = "console"
        delivery_status: Literal["sent", "failed"] = "sent"
        error_msg: str | None = None

        if self._webhook_url is not None:
            channel = "webhook"
            try:
                await self.send_webhook(event)
            except (SsrfBlockedError, httpx.HTTPError, OSError) as exc:
                delivery_status = "failed"
                error_msg = type(exc).__name__
                logger.warning(
                    "Alert webhook delivery failed",
                    extra={
                        "route_key": event.route_key,
                        "alert_type": event.alert_type.value,
                        "error_type": error_msg,
                    },
                )

        self._record_cooldown(
            event,
            cooldown_dt,
            channel=channel,
            delivery_status=delivery_status,
        )
        return AlertDeliveryResult(
            event=event,
            channel=channel,
            delivery_status=delivery_status,
            error=error_msg,
        )

    async def process_snapshots(
        self,
        snapshots: Sequence[TrainSnapshot],
        *,
        now_utc: datetime | None = None,
    ) -> list[AlertDeliveryResult]:
        """Process a batch of snapshots and return all delivered (non-suppressed) alerts."""
        results: list[AlertDeliveryResult] = []
        for snapshot in snapshots:
            result = await self.process_snapshot(snapshot, now_utc=now_utc)
            if result is not None:
                results.append(result)
        return results


__all__ = [
    "AlertDeliveryResult",
    "AlertEngine",
    "SsrfBlockedError",
    "ValidatedTarget",
    "resolve_and_pin_url",
    "validate_outbound_url",
    "validate_url_static",
]
