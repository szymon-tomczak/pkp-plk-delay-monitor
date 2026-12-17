"""Shared pytest fixtures for PKP PLK Train Delay & Punctuality Monitor."""

from __future__ import annotations

from pathlib import Path

import pytest

from plk_monitor.storage import SqliteStorage


@pytest.fixture
def project_root() -> Path:
    """Return repository root path."""
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def temp_db(tmp_path: Path) -> SqliteStorage:
    """Provide an initialized temporary SQLite WAL database."""
    db_path = tmp_path / "test_monitor.db"
    storage = SqliteStorage(f"sqlite:///{db_path.as_posix()}")
    storage.initialize()
    try:
        yield storage
    finally:
        storage.close()
