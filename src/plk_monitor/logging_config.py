"""Structured JSON/console logging and secret-redacting filter."""

from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any, Literal

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "ocp-apim-subscription-key",
        "x-auth-token",
        "cookie",
        "set-cookie",
        "webhook_url",
        "plk_api_key",
        "api_key",
        "access_token",
        "secret",
        "github_token",
        "x-access-token",
        "password",
        "client_secret",
    }
)

_SECRET_KEYS_PATTERN = "|".join(re.escape(k) for k in sorted(SENSITIVE_KEYS, key=len, reverse=True))
_NON_COOKIE_KEYS_PATTERN = "|".join(
    re.escape(k) for k in sorted(SENSITIVE_KEYS - {"cookie", "set-cookie"}, key=len, reverse=True)
)

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # 1. Double-quoted JSON/dict key-values
    (
        re.compile(
            rf'(?P<prefix>(["\'])(?:{_SECRET_KEYS_PATTERN})\2\s*[:=]\s*)"(?:\\.|[^"\\\r\n])*"',
            re.IGNORECASE,
        ),
        r'\g<prefix>"[REDACTED]"',
    ),
    # 2. Single-quoted JSON/dict key-values
    (
        re.compile(
            rf"(?P<prefix>([\"'])(?:{_SECRET_KEYS_PATTERN})\2\s*[:=]\s*)'(?:\\.|[^'\\\r\n])*'",
            re.IGNORECASE,
        ),
        r"\g<prefix>'[REDACTED]'",
    ),
    # 3. Unquoted Cookie/Set-Cookie headers
    (
        re.compile(
            r"""(?<![A-Za-z0-9_-])(?P<prefix>(?:cookie|set-cookie)\s*[:=]\s*)(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[^"'\r\n{}]+)""",
            re.IGNORECASE,
        ),
        r"\g<prefix>[REDACTED]",
    ),
    # 4. Unquoted webhook_url
    (
        re.compile(
            r"""(?<![A-Za-z0-9_-])(?P<prefix>webhook_url\s*[:=]\s*)(?!\[REDACTED\])(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|https?://[^\s"'<>)}\]]+|[^\s"',;}\]]+)""",
            re.IGNORECASE,
        ),
        r"\g<prefix>[REDACTED]",
    ),
    # 5. Unquoted header/config assignments (non-cookie)
    (
        re.compile(
            rf"""(?<![A-Za-z0-9_-])(?P<prefix>(?:{_NON_COOKIE_KEYS_PATTERN})\s*[:=]\s*)(?:(?:Bearer|ApiKey|Basic)\s+)?(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[A-Za-z0-9._~+/=-]+)""",
            re.IGNORECASE,
        ),
        r"\g<prefix>[REDACTED]",
    ),
    # 6. Standalone Bearer/ApiKey tokens
    (
        re.compile(
            r"""(?<![A-Za-z0-9_-])(?P<scheme>Bearer|ApiKey)\s+(?:"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|[A-Za-z0-9._~+/=-]+)""",
            re.IGNORECASE,
        ),
        r"\g<scheme> [REDACTED]",
    ),
    # 7. Query-string secret params
    (
        re.compile(
            r"""(?P<prefix>[?&](?:api_key|apikey|token|key|subscription-key|access_token|secret)=)[^&\s"'#]+""",
            re.IGNORECASE,
        ),
        r"\g<prefix>[REDACTED]",
    ),
)

_STANDARD_LOG_RECORD_ATTRS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)


def redact_text(text: str) -> str:
    """Apply ordered ReDoS-safe secret redaction regexes to a string."""
    result = text
    for pattern, replacement in _REDACTION_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def redact_value(value: Any) -> Any:
    """Recursively redact sensitive dict keys and string patterns."""
    if isinstance(value, dict):
        sanitized: dict[Any, Any] = {}
        for k, v in value.items():
            if isinstance(k, str) and k.strip().lower() in SENSITIVE_KEYS:
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = redact_value(v)
        return sanitized
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


class RedactingFilter(logging.Filter):
    """Logging filter that redacts secrets from args, extras, and formatted messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args is not None:
            record.args = redact_value(record.args)

        for key in list(record.__dict__.keys()):
            if key in _STANDARD_LOG_RECORD_ATTRS:
                continue
            if key.strip().lower() in SENSITIVE_KEYS:
                record.__dict__[key] = "[REDACTED]"
            else:
                record.__dict__[key] = redact_value(record.__dict__[key])

        rendered = record.getMessage()
        record.msg = redact_text(rendered)
        record.args = None
        if record.exc_text:
            record.exc_text = redact_text(record.exc_text)
        return True


class _JsonFormatter(logging.Formatter):
    """Compact UTC JSON log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class _ConsoleFormatter(logging.Formatter):
    """Human-readable console log formatter with exception redaction and CRLF neutralization."""

    def __init__(self) -> None:
        super().__init__(
            fmt="%(asctime)s %(levelname)-8s [%(name)s] %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%SZ",
        )

    def formatException(self, ei: Any) -> str:
        return redact_text(super().formatException(ei))

    def format(self, record: logging.LogRecord) -> str:
        # Neutralize CRLF log injection in the primary message line while keeping tracebacks intact.
        original_msg = record.msg
        if isinstance(original_msg, str):
            record.msg = original_msg.replace("\r", "\\r").replace("\n", "\\n")
        try:
            return super().format(record)
        finally:
            record.msg = original_msg


def configure_logging(
    level: str = "INFO",
    log_format: Literal["json", "console"] = "json",
) -> None:
    """Configure root and server loggers with RedactingFilter."""
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    redacting_filter = RedactingFilter()
    formatter: logging.Formatter = _JsonFormatter() if log_format == "json" else _ConsoleFormatter()

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)
    handler.addFilter(redacting_filter)

    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.addFilter(redacting_filter)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(logger_name)
        uv_logger.addFilter(redacting_filter)
        for existing_handler in uv_logger.handlers:
            existing_handler.addFilter(redacting_filter)

    if level.upper() != "DEBUG":
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
