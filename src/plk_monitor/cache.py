"""TTL cache layer with stale-if-error semantics."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class CachedSnapshot:
    """Immutable cached payload paired with freshness and UTC timestamp metadata."""

    payload: Any
    last_updated_utc: datetime
    stored_monotonic: float
    ttl_seconds: int
    data_version: str | None = None

    @property
    def last_updated_iso(self) -> str:
        """Return UTC ISO-8601 timestamp string."""
        utc_dt = (
            self.last_updated_utc.replace(tzinfo=UTC)
            if self.last_updated_utc.tzinfo is None
            else self.last_updated_utc.astimezone(UTC)
        )
        return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class CacheProtocol(Protocol):
    """Cache abstraction allowing InMemoryTTLCache or RedisCache replacement."""

    def get_with_stale(self, key: str) -> tuple[CachedSnapshot | None, bool]: ...

    def set(
        self,
        key: str,
        payload: Any,
        ttl_seconds: int | None = None,
        *,
        data_version: str | None = None,
        updated_at: datetime | None = None,
    ) -> CachedSnapshot: ...

    def delete(self, key: str) -> None: ...


class InMemoryTTLCache:
    """Monotonic-clock in-memory TTL cache supporting stale-if-error fallback."""

    def __init__(
        self,
        default_ttl_seconds: int = 60,
        *,
        monotonic_fn: Callable[[], float] | None = None,
        utc_now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if default_ttl_seconds < 1:
            raise ValueError("default_ttl_seconds must be >= 1")
        self._default_ttl_seconds = default_ttl_seconds
        self._monotonic_fn = monotonic_fn or time.monotonic
        self._utc_now_fn = utc_now_fn or (lambda: datetime.now(tz=UTC))
        self._entries: dict[str, CachedSnapshot] = {}
        self._lock = threading.Lock()

    def set(
        self,
        key: str,
        payload: Any,
        ttl_seconds: int | None = None,
        *,
        data_version: str | None = None,
        updated_at: datetime | None = None,
    ) -> CachedSnapshot:
        """Store or refresh a cached snapshot with monotonic expiry tracking."""
        ttl = self._default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if ttl < 1:
            raise ValueError("ttl_seconds must be >= 1")

        raw_utc = updated_at if updated_at is not None else self._utc_now_fn()
        utc_dt = raw_utc.replace(tzinfo=UTC) if raw_utc.tzinfo is None else raw_utc.astimezone(UTC)
        entry = CachedSnapshot(
            payload=payload,
            last_updated_utc=utc_dt,
            stored_monotonic=self._monotonic_fn(),
            ttl_seconds=ttl,
            data_version=data_version,
        )
        with self._lock:
            self._entries[key] = entry
        return entry

    def get_with_stale(self, key: str) -> tuple[CachedSnapshot | None, bool]:
        """Return (snapshot, is_stale). Returns (None, False) on cold start."""
        with self._lock:
            entry = self._entries.get(key)
        if entry is None:
            return None, False
        age = max(0.0, self._monotonic_fn() - entry.stored_monotonic)
        is_stale = age > entry.ttl_seconds
        return entry, is_stale

    def get_if_fresh(self, key: str) -> CachedSnapshot | None:
        """Return cached snapshot only if it is within TTL."""
        entry, is_stale = self.get_with_stale(key)
        if entry is None or is_stale:
            return None
        return entry

    def delete(self, key: str) -> None:
        """Remove a key from the cache."""
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        """Remove all entries from the cache."""
        with self._lock:
            self._entries.clear()
