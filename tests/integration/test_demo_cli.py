"""Integration tests for keyless --demo CLI, --once, --generate-daily-report, and ASGI app."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from PIL import Image

from plk_monitor.config import Settings, TrackedRouteConfig
from plk_monitor.daily_stats import CARD_HEIGHT, CARD_WIDTH, MAX_TWEET_LENGTH
from plk_monitor.main import create_asgi_app


def test_demo_cli_once_and_generate_daily_report_e2e(
    tmp_path: Path,
    project_root: Path,
) -> None:
    db_path = tmp_path / "demo.db"
    output_dir = tmp_path / "daily_stats"

    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
    env["DAILY_STATS_OUTPUT_DIR"] = str(output_dir)
    env["CONFIG_FILE"] = str(project_root / "config.yaml")
    env["FIXTURES_DIR"] = str(project_root / "fixtures")
    env["PLK_API_KEY"] = ""
    env["DEMO_MODE"] = "false"  # --demo CLI flag must override DEMO_MODE=false

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "plk_monitor",
            "--demo",
            "--once",
            "--generate-daily-report",
        ],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    assert db_path.exists()

    today_warsaw = datetime.now(tz=ZoneInfo("Europe/Warsaw")).date().isoformat()
    day_dir = output_dir / today_warsaw
    stats_path = day_dir / "stats.json"
    tweet_path = day_dir / "tweet.txt"
    card_path = day_dir / "summary_card.png"

    assert stats_path.exists()
    assert tweet_path.exists()
    assert card_path.exists()

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    assert stats["operating_date"] == today_warsaw
    assert stats["total_runs"] == 3
    assert stats["on_time_runs"] == 1
    assert stats["delayed_runs"] == 1
    assert stats["cancelled_runs"] == 1
    assert stats["max_delay_minutes"] == 22
    assert stats["quota_used_today"] >= 2

    tweet_text = tweet_path.read_text(encoding="utf-8").strip()
    assert 0 < len(tweet_text) <= MAX_TWEET_LENGTH
    assert "IC 1300" in tweet_text

    with Image.open(card_path) as img:
        assert img.format == "PNG"
        assert img.mode == "RGB"
        assert img.size == (CARD_WIDTH, CARD_HEIGHT)


def test_check_config_fails_fast_with_exit_2_on_placeholder_key(
    tmp_path: Path,
    project_root: Path,
) -> None:
    env = os.environ.copy()
    env["DEMO_MODE"] = "false"
    env["PLK_API_KEY"] = "changeme"
    env["CONFIG_FILE"] = str(project_root / "config.yaml")
    env["DATABASE_URL"] = f"sqlite:///{(tmp_path / 'unused.db').as_posix()}"

    proc = subprocess.run(
        [sys.executable, "-m", "plk_monitor", "--check-config"],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "changeme" not in proc.stderr
    assert "changeme" not in proc.stdout


def test_asgi_app_demo_lifespan_populates_status_and_health(
    tmp_path: Path,
    project_root: Path,
) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  demo_mode: true\n", encoding="utf-8")
    settings = Settings(
        DEMO_MODE=True,
        CONFIG_FILE=cfg,
        FIXTURES_DIR=project_root / "fixtures",
        DATABASE_URL=f"sqlite:///{(tmp_path / 'asgi_demo.db').as_posix()}",
        DAILY_STATS_OUTPUT_DIR=tmp_path / "daily_stats",
        tracked_routes=[
            TrackedRouteConfig(
                route_id="WAW-KRK-IC1300",
                train_number="IC 1300",
                carrier_code="IC",
                station_id="33506",
                station_name="Warszawa Centralna -> Krakow Glowny",
            ),
        ],
    )
    app = create_asgi_app(settings)
    with TestClient(app) as client:
        # Poll loop starts in lifespan background task; wait briefly if needed
        status_resp = client.get("/status")
        for _ in range(25):
            if status_resp.status_code == 200:
                break
            time.sleep(0.02)
            status_resp = client.get("/status")
        assert status_resp.status_code == 200
        body = status_resp.json()
        assert body["data_status"] == "fresh"
        assert body["total_routes"] == 1

        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "ok"
