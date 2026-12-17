"""Unit tests for InMemoryTTLCache freshness and stale-if-error semantics."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from plk_monitor.cache import InMemoryTTLCache


def test_cold_start_returns_none_and_not_stale() -> None:
    cache = InMemoryTTLCache(default_ttl_seconds=60)
    entry, is_stale = cache.get_with_stale("status")
    assert entry is None
    assert is_stale is False
    assert cache.get_if_fresh("status") is None


def test_fresh_within_ttl_then_stale_if_error_preserves_last_updated() -> None:
    mono = [100.0]
    utc_now = [datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)]
    cache = InMemoryTTLCache(
        default_ttl_seconds=60,
        monotonic_fn=lambda: mono[0],
        utc_now_fn=lambda: utc_now[0],
    )

    stored = cache.set("status", {"trains": [1, 2, 3]}, data_version="dv-1")
    assert stored.last_updated_iso == "2026-12-17T10:00:00Z"

    # Exactly at TTL boundary (60.0s) -> still fresh
    mono[0] = 160.0
    utc_now[0] += timedelta(seconds=60)
    entry_boundary, stale_boundary = cache.get_with_stale("status")
    assert entry_boundary is not None
    assert stale_boundary is False
    assert cache.get_if_fresh("status") is not None

    # Past TTL (60.1s) -> stale-if-error preserves original last_updated_utc
    mono[0] = 160.1
    utc_now[0] += timedelta(seconds=120)
    entry_stale, is_stale = cache.get_with_stale("status")
    assert entry_stale is not None
    assert is_stale is True
    assert entry_stale.last_updated_iso == "2026-12-17T10:00:00Z"
    assert entry_stale.payload == {"trains": [1, 2, 3]}
    assert cache.get_if_fresh("status") is None

    # Subsequent successful refresh restores freshness and updates last_updated_utc
    cache.set("status", {"trains": [4]}, data_version="dv-2")
    entry_refreshed, is_stale_after = cache.get_with_stale("status")
    assert entry_refreshed is not None
    assert is_stale_after is False
    assert entry_refreshed.data_version == "dv-2"
    assert entry_refreshed.last_updated_iso == "2026-12-17T10:03:00Z"


def test_delete_and_clear() -> None:
    cache = InMemoryTTLCache(default_ttl_seconds=60)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.delete("a")
    assert cache.get_with_stale("a") == (None, False)
    assert cache.get_with_stale("b")[0] is not None
    cache.clear()
    assert cache.get_with_stale("b") == (None, False)
