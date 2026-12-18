"""SSRF protection utilities: strict scheme/host checks, IP filtering, and DNS pinning."""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

_CGNAT_NETWORK = ipaddress.IPv4Network("100.64.0.0/10")
_BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata", "metadata.google.internal"})
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain")
_NUMERIC_LABEL_RE = re.compile(r"^(?:0[0-7]+|0x[0-9a-f]+|\d+)$", re.IGNORECASE | re.ASCII)

GetAddrInfoFn = Callable[..., list[Any]]


class SsrfBlockedError(ValueError):
    """Raised when an outbound URL or resolved IP fails SSRF security validation."""


@dataclass(frozen=True, slots=True)
class ValidatedTarget:
    """DNS-resolved and IP-pinned outbound target preventing DNS-rebinding TOCTOU."""

    original_url: str
    scheme: str
    hostname: str
    port: int
    path_and_query: str
    pinned_ip: str
    pinned_url: str
    host_header: str
    sni_hostname: str


def is_safe_public_ip(ip: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True iff ip is a globally routable public address (no private/loopback/mapped)."""
    try:
        addr = ipaddress.ip_address(ip) if isinstance(ip, str) else ip
    except ValueError:
        return False

    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return False

    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return False

    if not addr.is_global:
        return False

    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _normalize_hostname(raw_host: str) -> str:
    host = raw_host.strip().rstrip(".").lower()
    if not host:
        raise SsrfBlockedError("URL must include a non-empty hostname")
    if "%" in host or any(ch.isspace() or ord(ch) < 32 for ch in host):
        raise SsrfBlockedError("URL hostname contains prohibited characters or zone ID")
    return host


def _is_obfuscated_numeric_host(hostname: str) -> bool:
    labels = hostname.split(".")
    if len(labels) == 1 and _NUMERIC_LABEL_RE.fullmatch(labels[0]):
        return True
    if len(labels) <= 4 and all(_NUMERIC_LABEL_RE.fullmatch(lbl) for lbl in labels):
        try:
            ipaddress.IPv4Address(hostname)
            return False
        except ValueError:
            return True
    return False


def validate_url_static(
    raw_url: str,
    *,
    allowed_schemes: frozenset[str] = frozenset({"https"}),
    allowed_ports: frozenset[int] | None = None,
) -> tuple[str, str, int, str]:
    """Validate URL scheme, credentials, port, and static hostname/IP rules without DNS."""
    if not isinstance(raw_url, str):
        raise SsrfBlockedError("URL must be a string")
    cleaned = raw_url.strip()
    if not cleaned:
        raise SsrfBlockedError("URL must not be empty")
    if any(ch in cleaned for ch in ("\r", "\n", "\t", "\x00", "\\")):
        raise SsrfBlockedError("URL contains prohibited control or backslash characters")

    parsed = urlsplit(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in allowed_schemes:
        allowed_desc = ", ".join(sorted(allowed_schemes))
        raise SsrfBlockedError(f"URL scheme {scheme!r} is not allowed (expected: {allowed_desc})")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise SsrfBlockedError("URL must not contain embedded credentials")

    if not parsed.hostname:
        raise SsrfBlockedError("URL must include a valid hostname")

    hostname = _normalize_hostname(parsed.hostname)

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise SsrfBlockedError("URL contains an invalid port") from exc
    port = explicit_port if explicit_port is not None else (443 if scheme == "https" else 80)
    if allowed_ports is not None and port not in allowed_ports:
        raise SsrfBlockedError(f"Target port {port} is not allowed by SSRF guard")

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith(_BLOCKED_HOST_SUFFIXES):
        raise SsrfBlockedError(f"Target hostname {hostname!r} is blocked by SSRF guard")

    if _is_obfuscated_numeric_host(hostname):
        raise SsrfBlockedError(f"Obfuscated numeric hostname {hostname!r} is blocked by SSRF guard")

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is not None and not is_safe_public_ip(literal_ip):
        raise SsrfBlockedError(f"Target IP {hostname!r} is non-public or unsafe")

    path = parsed.path or "/"
    path_and_query = f"{path}?{parsed.query}" if parsed.query else path
    return scheme, hostname, port, path_and_query


def resolve_and_pin_url(
    raw_url: str,
    *,
    allowed_schemes: frozenset[str] = frozenset({"https"}),
    allowed_ports: frozenset[int] | None = None,
    getaddrinfo_fn: GetAddrInfoFn | None = None,
) -> ValidatedTarget:
    """Resolve hostname via DNS, validate every returned IP, and pin one IP literal."""
    scheme, hostname, port, path_and_query = validate_url_static(
        raw_url,
        allowed_schemes=allowed_schemes,
        allowed_ports=allowed_ports,
    )
    resolver = getaddrinfo_fn or socket.getaddrinfo

    try:
        addr_infos = resolver(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SsrfBlockedError(f"DNS resolution failed for host {hostname!r}") from exc

    if not addr_infos:
        raise SsrfBlockedError(f"DNS resolution returned no addresses for host {hostname!r}")

    resolved_ips: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr or not isinstance(sockaddr[0], str):
            raise SsrfBlockedError("Invalid socket address returned by DNS resolver")
        ip_str = sockaddr[0]
        if "%" in ip_str:
            raise SsrfBlockedError("Zone-scoped IP address is blocked by SSRF guard")
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise SsrfBlockedError("Unparseable IP address returned by DNS resolver") from exc
        if not is_safe_public_ip(ip_obj):
            raise SsrfBlockedError(
                f"Resolved IP {ip_obj} for host {hostname!r} is blocked by SSRF guard"
            )
        resolved_ips.append(ip_obj)

    ipv4_candidates = [ip for ip in resolved_ips if isinstance(ip, ipaddress.IPv4Address)]
    chosen_ip = ipv4_candidates[0] if ipv4_candidates else resolved_ips[0]
    pinned_ip = str(chosen_ip)
    pinned_host = f"[{pinned_ip}]" if isinstance(chosen_ip, ipaddress.IPv6Address) else pinned_ip
    pinned_url = f"{scheme}://{pinned_host}:{port}{path_and_query}"

    default_port = 443 if scheme == "https" else 80
    display_host = f"[{hostname}]" if ":" in hostname else hostname
    host_header = display_host if port == default_port else f"{display_host}:{port}"

    return ValidatedTarget(
        original_url=raw_url.strip(),
        scheme=scheme,
        hostname=hostname,
        port=port,
        path_and_query=path_and_query,
        pinned_ip=pinned_ip,
        pinned_url=pinned_url,
        host_header=host_header,
        sni_hostname=hostname,
    )


def validate_outbound_url(
    raw_url: str,
    *,
    allowed_schemes: frozenset[str] = frozenset({"https"}),
    allowed_ports: frozenset[int] | None = None,
    getaddrinfo_fn: GetAddrInfoFn | None = None,
) -> ValidatedTarget:
    """Validate and resolve an outbound URL against SSRF rules."""
    return resolve_and_pin_url(
        raw_url,
        allowed_schemes=allowed_schemes,
        allowed_ports=allowed_ports,
        getaddrinfo_fn=getaddrinfo_fn,
    )


__all__ = [
    "GetAddrInfoFn",
    "SsrfBlockedError",
    "ValidatedTarget",
    "is_safe_public_ip",
    "resolve_and_pin_url",
    "validate_outbound_url",
    "validate_url_static",
]
