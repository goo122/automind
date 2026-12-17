"""SSRF, domain/intranet allowlist, and DNS private-IP validation for outbound model URLs."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Sequence
from urllib.parse import urlparse

from app.model_gateway.protocols import GatewayError

DEFAULT_ALLOWED_PUBLIC_MODEL_DOMAINS: tuple[str, ...] = (
    "api.deepseek.com",
    "dashscope.aliyuncs.com",
    "api.openai.com",
)
_PROXY_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")


def _format_host_port(scheme: str, hostname: str, port: int | None) -> str:
    resolved_port = port if port is not None else (443 if scheme == "https" else 80)
    return f"{hostname.lower()}:{resolved_port}"


def _is_forbidden_ip(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_proxy_fake_ip: bool = False,
) -> bool:
    if (
        allow_proxy_fake_ip
        and isinstance(ip_obj, ipaddress.IPv4Address)
        and ip_obj in _PROXY_FAKE_IP_NET
    ):
        return False
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        return _is_forbidden_ip(ip_obj.ipv4_mapped, allow_proxy_fake_ip=allow_proxy_fake_ip)
    return False


def _default_dns_resolver(hostname: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            ips.append(sockaddr[0])
    return ips


def validate_endpoint_url(
    base_url: str,
    *,
    endpoint_class: str,
    allowed_intranet_hosts: Sequence[str] = (),
    allowed_public_domains: Sequence[str] | None = None,
    resolve_dns: bool = True,
    dns_resolver: Callable[[str, int], Sequence[str]] | None = None,
    allow_proxy_fake_ip: bool = False,
) -> str:
    """Validate outbound model endpoint against SSRF, domain allowlist, port, and DNS IP rules."""
    if endpoint_class == "mock":
        return ""
    if endpoint_class == "custom_blocked":
        raise GatewayError(
            "OUTBOUND_POLICY_DENIED",
            "Custom unapproved outbound model URLs are forbidden",
        )

    parsed = urlparse(base_url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise GatewayError("OUTBOUND_POLICY_DENIED", "Invalid outbound model endpoint URL")
    if parsed.username or parsed.password:
        raise GatewayError("OUTBOUND_POLICY_DENIED", "URL embedded credentials are forbidden")

    hostname = parsed.hostname.lower().rstrip(".")
    if endpoint_class == "cloud_public":
        if parsed.scheme != "https":
            raise GatewayError("OUTBOUND_POLICY_DENIED", "Cloud endpoints must use HTTPS")
        if parsed.port not in (None, 443):
            raise GatewayError(
                "OUTBOUND_POLICY_DENIED",
                f"Cloud endpoints must use HTTPS port 443 (got {parsed.port})",
            )
        if hostname in ("localhost", "localhost.localdomain"):
            raise GatewayError("OUTBOUND_POLICY_DENIED", "Loopback cloud endpoints are forbidden")
        try:
            ip = ipaddress.ip_address(hostname)
            raise GatewayError(
                "OUTBOUND_POLICY_DENIED",
                f"Direct IP targets ({ip}) are forbidden for cloud endpoints",
            )
        except ValueError:
            pass

        raw_domains = (
            DEFAULT_ALLOWED_PUBLIC_MODEL_DOMAINS
            if allowed_public_domains is None
            else allowed_public_domains
        )
        normalized_domains = {d.strip().lower().rstrip(".") for d in raw_domains if d.strip()}
        if hostname not in normalized_domains:
            raise GatewayError(
                "OUTBOUND_POLICY_DENIED",
                f"Cloud model domain '{hostname}' is not in the outbound allowlist",
            )

        if resolve_dns:
            resolver = dns_resolver or _default_dns_resolver
            try:
                resolved_ips = list(resolver(hostname, 443))
            except OSError as exc:
                raise GatewayError(
                    "OUTBOUND_POLICY_DENIED",
                    f"DNS resolution failed for cloud endpoint '{hostname}': {exc}",
                ) from exc
            if not resolved_ips:
                raise GatewayError(
                    "OUTBOUND_POLICY_DENIED",
                    f"DNS returned no addresses for cloud endpoint '{hostname}'",
                )
            for raw_ip in resolved_ips:
                try:
                    ip_obj = ipaddress.ip_address(raw_ip.split("%", 1)[0])
                except ValueError as exc:
                    raise GatewayError(
                        "OUTBOUND_POLICY_DENIED",
                        f"Invalid resolved IP '{raw_ip}' for '{hostname}'",
                    ) from exc
                if _is_forbidden_ip(ip_obj, allow_proxy_fake_ip=allow_proxy_fake_ip):
                    raise GatewayError(
                        "OUTBOUND_POLICY_DENIED",
                        f"Cloud endpoint '{hostname}' resolved to forbidden private/reserved IP",
                    )
    elif endpoint_class == "intranet":
        host_port = _format_host_port(parsed.scheme, hostname, parsed.port)
        normalized_allow = {
            item.strip().lower() for item in allowed_intranet_hosts if item.strip()
        }
        if host_port not in normalized_allow:
            raise GatewayError(
                "OUTBOUND_POLICY_DENIED",
                f"Intranet host '{host_port}' is not in exact allowlist",
            )
    else:
        raise GatewayError("OUTBOUND_POLICY_DENIED", f"Unknown endpoint_class '{endpoint_class}'")

    return base_url.rstrip("/")
