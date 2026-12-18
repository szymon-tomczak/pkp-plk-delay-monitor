"""Unit tests for SSRF guard, DNS IP pinning, SNI hostname, and redirect rejection."""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from plk_monitor.alerts import AlertEngine
from plk_monitor.config import load_settings
from plk_monitor.http_client import PlkUpstreamError, ResilientHttpClient
from plk_monitor.models import AlertEvent, AlertType
from plk_monitor.quota import DualWindowBudgeter, RequestPurpose
from plk_monitor.ssrf import (
    SsrfBlockedError,
    is_safe_public_ip,
    resolve_and_pin_url,
    validate_outbound_url,
    validate_url_static,
)
from plk_monitor.storage import SqliteStorage


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://hooks.example.com/alert",
        "file:///etc/passwd",
        "ftp://hooks.example.com/alert",
        "javascript:alert(1)",
        "gopher://127.0.0.1:6379/_INFO",
        "https://user:pass@hooks.example.com/alert",
        "https://token@hooks.example.com/alert",
        "https://hooks.example.com/alert\nHost: evil.com",
        "https://localhost/alert",
        "https://localhost./alert",
        "https://api.localhost/alert",
        "https://internal.local/alert",
        "https://metadata.google.internal/computeMetadata/v1/",
        "https://127.0.0.1/alert",
        "https://127.0.1.1:8443/alert",
        "https://10.0.0.1/alert",
        "https://172.16.0.1/alert",
        "https://192.168.1.1/alert",
        "https://169.254.169.254/latest/meta-data/",
        "https://100.64.0.1/alert",
        "https://0.0.0.0/alert",
        "https://224.0.0.1/alert",
        "https://2130706433/alert",
        "https://0x7f000001/alert",
        "https://0177.0.0.1/alert",
        "https://[::1]/alert",
        "https://[fe80::1]/alert",
        "https://[fc00::1]/alert",
        "https://[fd12:3456::1]/alert",
        "https://[::ffff:127.0.0.1]/alert",
        "https://[::ffff:10.0.0.1]/alert",
        "https://[::ffff:8.8.8.8]/alert",
        "https://hooks.example.com\\@127.0.0.1/alert",
    ],
)
def test_ssrf_static_rejects_unsafe_schemes_hosts_and_ips(bad_url: str) -> None:
    with pytest.raises(SsrfBlockedError):
        validate_url_static(bad_url)


def test_ssrf_static_rejects_disallowed_ports_for_webhooks() -> None:
    with pytest.raises(SsrfBlockedError, match="port"):
        validate_url_static(
            "https://hooks.example.com:6379/alert",
            allowed_schemes=frozenset({"https"}),
            allowed_ports=frozenset({443}),
        )


def test_ssrf_allows_http_only_when_explicitly_permitted_still_blocking_private() -> None:
    scheme, host, port, path = validate_url_static(
        "http://api.example.com/status",
        allowed_schemes=frozenset({"http", "https"}),
    )
    assert scheme == "http"
    assert host == "api.example.com"
    assert port == 80
    assert path == "/status"

    with pytest.raises(SsrfBlockedError):
        validate_url_static(
            "http://169.254.169.254/latest",
            allowed_schemes=frozenset({"http", "https"}),
        )


@pytest.mark.parametrize(
    ("ip_str", "expected"),
    [
        ("93.184.216.34", True),
        ("1.1.1.1", True),
        ("2606:4700:4700::1111", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.5.4", False),
        ("192.168.0.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("0.0.0.0", False),  # noqa: S104
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),
        ("::ffff:93.184.216.34", False),
        ("not-an-ip", False),
    ],
)
def test_is_safe_public_ip_matrix(ip_str: str, expected: bool) -> None:
    assert is_safe_public_ip(ip_str) is expected


@pytest.mark.parametrize(
    "resolved_ips",
    [
        ["127.0.0.1"],
        ["10.20.30.40"],
        ["169.254.169.254"],
        ["100.64.1.1"],
        ["::1"],
        ["::ffff:127.0.0.1"],
        ["93.184.216.34", "127.0.0.1"],  # dual-record DNS attack
        ["93.184.216.34", "169.254.169.254"],
    ],
)
def test_resolve_and_pin_rejects_unsafe_dns_answers(resolved_ips: list[str]) -> None:
    def fake_getaddrinfo(host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in resolved_ips]

    with pytest.raises(SsrfBlockedError):
        resolve_and_pin_url(
            "https://hooks.example.com/webhook?v=1",
            getaddrinfo_fn=fake_getaddrinfo,
        )


def test_resolve_and_pin_handles_dns_errors_and_empty_results() -> None:
    def failing_dns(host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        raise socket.gaierror("NXDOMAIN")

    with pytest.raises(SsrfBlockedError):
        validate_outbound_url("https://nonexistent.example.com/hook", getaddrinfo_fn=failing_dns)

    with pytest.raises(SsrfBlockedError):
        validate_outbound_url(
            "https://empty.example.com/hook",
            getaddrinfo_fn=lambda h, p, **_: [],
        )


def test_resolve_and_pin_builds_pinned_url_host_header_and_sni() -> None:
    def public_dns(host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    target = resolve_and_pin_url(
        "https://hooks.example.com/events/notify?src=plk",
        getaddrinfo_fn=public_dns,
    )
    assert target.pinned_ip == "93.184.216.34"
    assert target.pinned_url == "https://93.184.216.34:443/events/notify?src=plk"
    assert target.host_header == "hooks.example.com"
    assert target.sni_hostname == "hooks.example.com"


async def test_webhook_uses_ip_pinning_sni_and_rejects_redirects() -> None:
    captured_requests: list[httpx.Request] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(204)

    event = AlertEvent(
        route_key="WAW-KRK-IC1300",
        train_number="IC 1300",
        station_name="Warszawa Centralna",
        operating_date="2026-12-17",
        alert_type=AlertType.DELAY,
        threshold_minutes=15,
        observed_delay_minutes=22,
        dedup_key="WAW-KRK-IC1300:2026-12-17:delay:2026-12-17T08:00:00Z",
        cooldown_until="2026-12-17T09:00:00Z",
        sent_at="2026-12-17T08:00:00Z",
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        engine = AlertEngine(
            webhook_url=SecretStr("https://hooks.example.com/alerts"),
            getaddrinfo_fn=lambda h, p, **_: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", p))
            ],
            http_client=client,
        )
        target = await engine.send_webhook(event)
        assert target.pinned_ip == "93.184.216.34"

    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req.url.host == "93.184.216.34"
    assert str(req.url) == "https://93.184.216.34/alerts"
    assert req.headers["host"] == "hooks.example.com"
    assert req.extensions.get("sni_hostname") == "hooks.example.com"

    # Redirect response must NEVER be followed and must raise SsrfBlockedError
    redirect_transport = httpx.MockTransport(
        lambda req: httpx.Response(302, headers={"Location": "https://127.0.0.1/admin"})
    )
    async with httpx.AsyncClient(transport=redirect_transport) as client:
        engine_redir = AlertEngine(
            webhook_url=SecretStr("https://hooks.example.com/alerts"),
            getaddrinfo_fn=lambda h, p, **_: [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", p))
            ],
            http_client=client,
        )
        with pytest.raises(SsrfBlockedError):
            await engine_redir.send_webhook(event)


def test_config_rejects_ssrf_webhook_urls(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yaml"
    cfg.write_text("app:\n  demo_mode: false\n", encoding="utf-8")

    for bad in (
        "http://hooks.example.com/a",
        "https://localhost/a",
        "https://127.0.0.1/a",
        "https://169.254.169.254/latest",
        "https://[::1]/a",
        "https://[::ffff:127.0.0.1]/a",
    ):
        with pytest.raises(ValidationError):
            load_settings(
                cli_overrides={"CONFIG_FILE": cfg, "ALERT_WEBHOOK_URL": bad},
                env_file=None,
            )


async def test_http_client_rejects_redirects_consistently(temp_db: SqliteStorage) -> None:
    settings = load_settings(
        cli_overrides={
            "DEMO_MODE": False,
            "PLK_API_KEY": SecretStr("valid_test_api_key_123456"),
        },
        env_file=None,
    )
    now = datetime(2026, 12, 17, 10, 0, 0, tzinfo=UTC)
    budgeter = DualWindowBudgeter.from_settings(temp_db.connection, settings, now_fn=lambda: now)

    transport = httpx.MockTransport(
        lambda req: httpx.Response(302, headers={"Location": "http://169.254.169.254/latest"})
    )
    async with httpx.AsyncClient(
        base_url=str(settings.PLK_API_BASE_URL).rstrip("/"),
        transport=transport,
        follow_redirects=False,
    ) as raw_client:
        http = ResilientHttpClient(settings, budgeter, client=raw_client, now_fn=lambda: now)
        with pytest.raises(PlkUpstreamError, match="redirect"):
            await http.get("/data-version", purpose=RequestPurpose.VERSION_CHECK)
