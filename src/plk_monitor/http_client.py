"""Resilient single-poller HTTP client with TLS >= 1.2, retry/backoff, and 410/429 handling."""

from __future__ import annotations

import asyncio
import logging
import math
import random
import ssl
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from plk_monitor.config import Settings
from plk_monitor.quota import DualWindowBudgeter, QuotaExhaustedError, RequestPurpose
from plk_monitor.ssrf import (
    SsrfBlockedError,
    ValidatedTarget,
    is_safe_public_ip,
    resolve_and_pin_url,
    validate_outbound_url,
    validate_url_static,
)

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
_FAIL_FAST_AUTH_CODES: frozenset[int] = frozenset({401, 403})
_FAIL_FAST_CLIENT_CODES: frozenset[int] = frozenset({400, 404, 422})
_SYSTEM_RANDOM = random.SystemRandom()


class PlkHttpError(Exception):
    """Base exception for PKP PLK HTTP client failures."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class CursorExpiredError(PlkHttpError):
    """Raised on HTTP 410 Gone when the supplied ?since= dataVersion cursor expired."""


class PlkAuthError(PlkHttpError):
    """Raised immediately on HTTP 401/403 authentication or authorization failures."""


class PlkClientError(PlkHttpError):
    """Raised immediately on non-retryable 4xx client errors (400/404/422)."""


class PlkUpstreamError(PlkHttpError):
    """Raised when upstream retries are exhausted, aborted, or non-retryable 5xx occurs."""


def create_strict_ssl_context() -> ssl.SSLContext:
    """Create a strict TLS >= 1.2 SSLContext with certificate and hostname verification."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.check_hostname = True
    return ctx


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(tz=UTC)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_retry_after(
    header_value: str | None,
    *,
    now_utc: datetime | None = None,
    max_seconds: int = 900,
) -> int | None:
    """Parse Retry-After as strict non-negative ASCII int or RFC 7231 HTTP-date, clamped."""
    if header_value is None:
        return None
    stripped = header_value.strip()
    if not stripped:
        return None

    if stripped.isascii() and stripped.isdigit():
        seconds = int(stripped)
        return max(1, min(seconds, max_seconds))

    try:
        parsed_dt = parsedate_to_datetime(stripped)
    except (TypeError, ValueError, OverflowError):
        return None

    if parsed_dt is None:
        return None
    if parsed_dt.tzinfo is None:
        parsed_dt = parsed_dt.replace(tzinfo=UTC)

    ref_utc = _ensure_utc(now_utc)
    delta_seconds = math.ceil((parsed_dt.astimezone(UTC) - ref_utc).total_seconds())
    return max(1, min(delta_seconds, max_seconds))


def compute_full_jitter_backoff(
    attempt: int,
    *,
    base_seconds: float = 2.0,
    cap_seconds: float = 60.0,
    uniform_fn: Callable[[float, float], float] | None = None,
) -> float:
    """Compute exponential backoff with full jitter in [0, min(cap, base * 2**attempt)]."""
    upper = min(cap_seconds, base_seconds * (2**attempt))
    rng = uniform_fn or _SYSTEM_RANDOM.uniform
    return float(rng(0.0, max(0.0, upper)))


class ResilientHttpClient:
    """Quota-aware async HTTP client enforcing strict TLS >= 1.2 and bounded retries."""

    def __init__(
        self,
        settings: Settings,
        budgeter: DualWindowBudgeter,
        *,
        client: httpx.AsyncClient | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] | None = None,
        now_fn: Callable[[], datetime] | None = None,
        uniform_fn: Callable[[float, float], float] | None = None,
        remaining_poll_window_fn: Callable[[], float] | None = None,
    ) -> None:
        self._settings = settings
        self._budgeter = budgeter
        self._sleep_fn = sleep_fn or asyncio.sleep
        self._now_fn = now_fn or (lambda: datetime.now(tz=UTC))
        self._uniform_fn = uniform_fn
        self._remaining_poll_window_fn = remaining_poll_window_fn

        self._owns_client = client is None
        if client is not None:
            self._client = client
        else:
            allowed_schemes = (
                frozenset({"https"}) if not settings.DEMO_MODE else frozenset({"http", "https"})
            )
            validate_url_static(str(settings.PLK_API_BASE_URL), allowed_schemes=allowed_schemes)
            timeout = httpx.Timeout(
                connect=settings.HTTP_CONNECT_TIMEOUT_SECONDS,
                read=settings.HTTP_READ_TIMEOUT_SECONDS,
                write=5.0,
                pool=5.0,
            )
            self._client = httpx.AsyncClient(
                base_url=str(settings.PLK_API_BASE_URL).rstrip("/"),
                verify=create_strict_ssl_context(),
                follow_redirects=False,
                timeout=timeout,
            )

    def _build_auth_headers(self) -> dict[str, str]:
        raw_key = self._settings.PLK_API_KEY.get_secret_value().strip()
        header_name = self._settings.PLK_API_AUTH_HEADER
        headers: dict[str, str] = {"Accept": "application/json"}
        if raw_key:
            if header_name == "Authorization" and not raw_key.lower().startswith(
                ("bearer ", "apikey ")
            ):
                headers[header_name] = f"Bearer {raw_key}"
            else:
                headers[header_name] = raw_key
        return headers

    def _should_abort_retry(self, sleep_seconds: float, now_utc: datetime) -> bool:
        if not self._budgeter.can_acquire(RequestPurpose.RETRY, now_utc=now_utc):
            return True
        if self._remaining_poll_window_fn is not None:
            remaining = self._remaining_poll_window_fn()
            if sleep_seconds > remaining:
                return True
        return False

    async def request(
        self,
        method: str,
        path: str,
        *,
        purpose: RequestPurpose,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Execute an HTTP request with pre-send quota billing and bounded retries."""
        normalized_path = path if path.startswith("/") else f"/{path}"
        max_retries = self._settings.MAX_RETRIES

        for attempt in range(max_retries + 1):
            attempt_purpose = purpose if attempt == 0 else RequestPurpose.RETRY
            now_utc = _ensure_utc(self._now_fn())
            self._budgeter.acquire(attempt_purpose, now_utc=now_utc)

            try:
                response = await self._client.request(
                    method=method,
                    url=normalized_path,
                    params=params,
                    headers=self._build_auth_headers(),
                )
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                self._budgeter.record_failure(now_utc=_ensure_utc(self._now_fn()))
                if attempt >= max_retries:
                    raise PlkUpstreamError(
                        f"Upstream error after {attempt + 1} attempts: {type(exc).__name__}"
                    ) from exc
                sleep_s = compute_full_jitter_backoff(
                    attempt,
                    base_seconds=self._settings.RETRY_BACKOFF_BASE_SECONDS,
                    cap_seconds=self._settings.RETRY_BACKOFF_CAP_SECONDS,
                    uniform_fn=self._uniform_fn,
                )
                check_utc = _ensure_utc(self._now_fn())
                if self._should_abort_retry(sleep_s, check_utc):
                    raise PlkUpstreamError(
                        "Retry aborted due to exhausted retry quota or exceeded poll window"
                    ) from exc
                logger.warning(
                    "Retrying upstream request after transport error",
                    extra={
                        "path": normalized_path,
                        "attempt": attempt + 1,
                        "sleep_seconds": round(sleep_s, 3),
                        "error_type": type(exc).__name__,
                    },
                )
                await self._sleep_fn(sleep_s)
                continue

            status = response.status_code
            if 200 <= status < 300:
                return response

            if status == 410:
                raise CursorExpiredError(
                    "Supplied since cursor expired (HTTP 410 Gone)",
                    status_code=410,
                )

            if 300 <= status < 400:
                self._budgeter.record_failure(now_utc=_ensure_utc(self._now_fn()))
                raise PlkUpstreamError(
                    f"Upstream redirect HTTP {status} rejected (redirects disabled)",
                    status_code=status,
                )

            self._budgeter.record_failure(now_utc=_ensure_utc(self._now_fn()))

            if status in _FAIL_FAST_AUTH_CODES:
                raise PlkAuthError(
                    f"PKP PLK API authentication failed with HTTP {status}",
                    status_code=status,
                )

            if status in _FAIL_FAST_CLIENT_CODES:
                raise PlkClientError(
                    f"PKP PLK API rejected request with HTTP {status}",
                    status_code=status,
                )

            if status in _RETRYABLE_STATUS_CODES:
                if attempt >= max_retries:
                    raise PlkUpstreamError(
                        f"Upstream HTTP {status} after {attempt + 1} attempts",
                        status_code=status,
                    )
                retry_now = _ensure_utc(self._now_fn())
                if status == 429:
                    parsed_ra = parse_retry_after(
                        response.headers.get("Retry-After"),
                        now_utc=retry_now,
                        max_seconds=self._settings.RETRY_AFTER_MAX_SECONDS,
                    )
                    sleep_s = (
                        float(parsed_ra)
                        if parsed_ra is not None
                        else compute_full_jitter_backoff(
                            attempt,
                            base_seconds=self._settings.RETRY_BACKOFF_BASE_SECONDS,
                            cap_seconds=self._settings.RETRY_BACKOFF_CAP_SECONDS,
                            uniform_fn=self._uniform_fn,
                        )
                    )
                else:
                    sleep_s = compute_full_jitter_backoff(
                        attempt,
                        base_seconds=self._settings.RETRY_BACKOFF_BASE_SECONDS,
                        cap_seconds=self._settings.RETRY_BACKOFF_CAP_SECONDS,
                        uniform_fn=self._uniform_fn,
                    )

                if self._should_abort_retry(sleep_s, retry_now):
                    raise PlkUpstreamError(
                        f"Retry aborted on HTTP {status} due to quota or poll window limit",
                        status_code=status,
                    )
                logger.warning(
                    "Retrying upstream request after HTTP status",
                    extra={
                        "path": normalized_path,
                        "status_code": status,
                        "attempt": attempt + 1,
                        "sleep_seconds": round(sleep_s, 3),
                    },
                )
                await self._sleep_fn(sleep_s)
                continue

            raise PlkUpstreamError(
                f"Unexpected non-retryable upstream HTTP {status}",
                status_code=status,
            )

        raise PlkUpstreamError("Exhausted retry loop unexpectedly")

    async def get(
        self,
        path: str,
        *,
        purpose: RequestPurpose,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """Execute a GET request through the quota-aware retry loop."""
        return await self.request("GET", path, purpose=purpose, params=params)

    async def aclose(self) -> None:
        """Close the owned httpx.AsyncClient."""
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> ResilientHttpClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()


__all__ = [
    "CursorExpiredError",
    "PlkAuthError",
    "PlkClientError",
    "PlkHttpError",
    "PlkUpstreamError",
    "QuotaExhaustedError",
    "ResilientHttpClient",
    "SsrfBlockedError",
    "ValidatedTarget",
    "compute_full_jitter_backoff",
    "create_strict_ssl_context",
    "is_safe_public_ip",
    "parse_retry_after",
    "resolve_and_pin_url",
    "validate_outbound_url",
    "validate_url_static",
]
