"""Unit tests for configuration precedence, fail-fast secrets, and regex/bounds validation."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from plk_monitor.config import (
    TrackedRouteConfig,
    load_settings,
    validate_runtime_secrets,
)
from plk_monitor.main import main


def _write_yaml(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_precedence_cli_over_env_over_yaml_over_defaults(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixtures_dir = tmp_path / "fixtures"
    fixtures_dir.mkdir()
    cfg_file = _write_yaml(
        tmp_path / "config.yaml",
        f"""
app:
  timezone: "Europe/Warsaw"
  demo_mode: false
  fixtures_dir: "{fixtures_dir.as_posix()}"
polling:
  peak_interval_seconds: 120
""",
    )
    env_file = tmp_path / ".env"
    env_file.write_text("POLL_INTERVAL_PEAK_SECONDS=150\n", encoding="utf-8")

    # YAML overrides default (90 -> 120), .env overrides YAML (120 -> 150)
    settings_env = load_settings(
        cli_overrides={"CONFIG_FILE": cfg_file},
        env_file=env_file,
    )
    assert settings_env.POLL_INTERVAL_PEAK_SECONDS == 150

    # OS env overrides .env (150 -> 180)
    monkeypatch.setenv("POLL_INTERVAL_PEAK_SECONDS", "180")
    settings_os_env = load_settings(
        cli_overrides={"CONFIG_FILE": cfg_file},
        env_file=env_file,
    )
    assert settings_os_env.POLL_INTERVAL_PEAK_SECONDS == 180

    # CLI override overrides OS env (DEMO_MODE False -> True)
    settings_cli = load_settings(
        cli_overrides={"CONFIG_FILE": cfg_file, "DEMO_MODE": True},
        env_file=env_file,
    )
    assert settings_cli.DEMO_MODE is True


@pytest.mark.parametrize(
    "bad_key",
    ["", "   ", "short_key", "changeme", "your_api_key_here", "replace_me", "demo", "test"],
)
def test_validate_runtime_secrets_exits_2_without_echoing_key(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    bad_key: str,
) -> None:
    cfg_file = _write_yaml(tmp_path / "config.yaml", "app:\n  demo_mode: false\n")
    settings = load_settings(
        cli_overrides={
            "CONFIG_FILE": cfg_file,
            "DEMO_MODE": False,
            "PLK_API_KEY": SecretStr(bad_key),
        },
        env_file=None,
    )
    with pytest.raises(SystemExit) as exc_info:
        validate_runtime_secrets(settings)
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    if bad_key.strip():
        assert bad_key not in captured.err
        assert bad_key not in captured.out


def test_cli_check_config_exits_2_on_placeholder_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_file = _write_yaml(tmp_path / "config.yaml", "app:\n  demo_mode: false\n")
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("PLK_API_KEY", "changeme")
    monkeypatch.setenv("CONFIG_FILE", str(cfg_file))

    with pytest.raises(SystemExit) as exc_info:
        main(["--check-config"])
    assert exc_info.value.code == 2
    captured = capsys.readouterr()
    assert "changeme" not in captured.err


def test_cli_check_config_passes_in_demo_mode(
    tmp_path: Path,
    project_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "cli_check.db"
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("FIXTURES_DIR", str(project_root / "fixtures"))
    exit_code = main(["--demo", "--config", str(project_root / "config.yaml"), "--check-config"])
    assert exit_code == 0
    assert db_path.exists()


def test_regex_and_bounds_validation(tmp_path: Path) -> None:
    cfg_file = _write_yaml(tmp_path / "config.yaml", "app:\n  demo_mode: false\n")

    # Invalid schedule time
    with pytest.raises(ValidationError):
        load_settings(
            cli_overrides={"CONFIG_FILE": cfg_file, "DAILY_STATS_SCHEDULE_TIME": "24:00"},
            env_file=None,
        )

    # Effective cap == 0 rejected
    with pytest.raises(ValidationError):
        load_settings(
            cli_overrides={
                "CONFIG_FILE": cfg_file,
                "PLK_RATE_LIMIT_PER_HOUR": 1,
                "PLK_SAFETY_MARGIN_PERCENT": 50,
            },
            env_file=None,
        )

    # Invalid timezone rejected
    with pytest.raises(ValidationError):
        load_settings(
            cli_overrides={"CONFIG_FILE": cfg_file, "TIMEZONE": "Mars/Olympus"},
            env_file=None,
        )

    # Webhook URL normalization and https/credentials checks
    s_empty = load_settings(
        cli_overrides={"CONFIG_FILE": cfg_file, "ALERT_WEBHOOK_URL": "   "},
        env_file=None,
    )
    assert s_empty.ALERT_WEBHOOK_URL is None

    with pytest.raises(ValidationError):
        load_settings(
            cli_overrides={
                "CONFIG_FILE": cfg_file,
                "ALERT_WEBHOOK_URL": "https://user:pass@hooks.example.com/alert",
            },
            env_file=None,
        )

    # TrackedRouteConfig trailing newline rejected
    with pytest.raises(ValidationError):
        TrackedRouteConfig(
            route_id="WAW-KRK-IC1300\n",
            train_number="IC 1300",
            station_id="33506",
            station_name="Warszawa",
        )

    with pytest.raises(ValidationError):
        TrackedRouteConfig(
            route_id="WAW-KRK-IC1300",
            train_number="IC\t1300",
            station_id="33506",
            station_name="Warszawa",
        )


def test_yaml_extra_forbid_rejects_unknown_keys(tmp_path: Path) -> None:
    cfg_file = _write_yaml(
        tmp_path / "bad_config.yaml",
        "app:\n  unknown_key: 123\n",
    )
    with pytest.raises(ValidationError):
        load_settings(cli_overrides={"CONFIG_FILE": cfg_file}, env_file=None)


def test_default_database_url_separates_demo_and_live(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    fixtures_dir = tmp_path / "fixtures"
    fixtures_dir.mkdir()
    cfg_file = _write_yaml(tmp_path / "config.yaml", "app:\n  demo_mode: false\n")

    live_settings = load_settings(
        cli_overrides={"CONFIG_FILE": cfg_file, "DEMO_MODE": False},
        env_file=None,
    )
    demo_settings = load_settings(
        cli_overrides={
            "CONFIG_FILE": cfg_file,
            "DEMO_MODE": True,
            "FIXTURES_DIR": fixtures_dir,
        },
        env_file=None,
    )
    explicit_settings = load_settings(
        cli_overrides={
            "CONFIG_FILE": cfg_file,
            "DEMO_MODE": False,
            "DATABASE_URL": "sqlite:///./data/custom.db",
        },
        env_file=None,
    )

    assert live_settings.DATABASE_URL == "sqlite:///./data/monitor_live.db"
    assert demo_settings.DATABASE_URL == "sqlite:///./data/monitor_demo.db"
    assert live_settings.DATABASE_URL != demo_settings.DATABASE_URL
    assert explicit_settings.DATABASE_URL == "sqlite:///./data/custom.db"


def test_default_daily_schedule_time_is_10am(project_root: Path) -> None:
    cfg = load_settings(
        cli_overrides={"CONFIG_FILE": project_root / "config.yaml", "DEMO_MODE": True},
        env_file=None,
    )
    assert cfg.DAILY_STATS_SCHEDULE_TIME == "10:00"
