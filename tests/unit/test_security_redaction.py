"""Unit tests for RedactingFilter, strict TLS >= 1.2, and AST security checks."""

from __future__ import annotations

import ast
import logging
import ssl
from pathlib import Path

from plk_monitor.http_client import create_strict_ssl_context
from plk_monitor.logging_config import RedactingFilter


def _make_record(
    msg: str,
    args: tuple[object, ...] | dict[str, object] | None = None,
    extra: dict[str, object] | None = None,
) -> logging.LogRecord:
    record = logging.LogRecord(
        name="plk_monitor.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=args,
        exc_info=None,
    )
    if extra:
        for k, v in extra.items():
            setattr(record, k, v)
    return record


def test_redacting_filter_headers_query_params_and_extras() -> None:
    flt = RedactingFilter()
    secret = "super_secret_token_value_12345"

    # 1. Header & JSON styles
    rec1 = _make_record(
        f'Headers: X-API-Key: {secret}, "Authorization": "Bearer {secret}", '
        f"Ocp-Apim-Subscription-Key={secret}, Cookie: session={secret}"
    )
    assert flt.filter(rec1) is True
    assert secret not in str(rec1.msg)
    assert "[REDACTED]" in str(rec1.msg)

    # 2. Query string secret params & non-secret route_key preserved
    rec2 = _make_record(
        f"GET https://pdp-api.plk-sa.pl/api/v1/operations?route_key=WAW-KRK-IC1300&api_key={secret}&token=tok123"
    )
    assert flt.filter(rec2) is True
    assert secret not in str(rec2.msg)
    assert "tok123" not in str(rec2.msg)
    assert "route_key=WAW-KRK-IC1300" in str(rec2.msg)

    # 3. %-format args dict redaction
    rec3 = _make_record(
        "Request payload: %s",
        args=({"X-API-Key": secret, "route_key": "WAW-KRK-IC1300"},),
    )
    assert flt.filter(rec3) is True
    assert rec3.args is None
    assert secret not in str(rec3.msg)
    assert "WAW-KRK-IC1300" in str(rec3.msg)

    # 4. Structured extra redaction
    rec4 = _make_record(
        "Sending webhook",
        extra={"webhook_url": "https://hooks.example.com/secret/abc", "route_key": "EIP-3500"},
    )
    assert flt.filter(rec4) is True
    assert rec4.__dict__["webhook_url"] == "[REDACTED]"
    assert rec4.__dict__["route_key"] == "EIP-3500"


def test_tls_strict_ssl_context_and_ast_no_verify_false(project_root: Path) -> None:
    ctx = create_strict_ssl_context()
    assert ctx.minimum_version is not None
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    assert ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.check_hostname is True

    src_dir = project_root / "src" / "plk_monitor"
    for py_file in src_dir.rglob("*.py"):
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.keyword)
                and node.arg == "verify"
                and isinstance(node.value, ast.Constant)
                and node.value.value is False
            ):
                raise AssertionError(f"Prohibited verify=False found in {py_file}")
            if isinstance(node, ast.Attribute) and node.attr == "CERT_NONE":
                raise AssertionError(f"Prohibited ssl.CERT_NONE found in {py_file}")


def test_console_formatter_redacts_exceptions_and_neutralizes_crlf() -> None:
    from plk_monitor.logging_config import _ConsoleFormatter

    fmt = _ConsoleFormatter()
    secret = "super_secret_console_token_987654"
    try:
        raise RuntimeError(f"Failed request Authorization: Bearer {secret}")
    except RuntimeError:
        import sys

        exc_info = sys.exc_info()

    record = logging.LogRecord(
        name="plk_monitor.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Line1\r\nFAKE_LOG_ENTRY",
        args=None,
        exc_info=exc_info,
    )
    rendered = fmt.format(record)
    assert secret not in rendered
    assert "[REDACTED]" in rendered
    first_line = rendered.splitlines()[0]
    assert "Line1\\r\\nFAKE_LOG_ENTRY" in first_line
