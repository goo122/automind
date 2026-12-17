"""Unit tests for outbound model URL allowlist, port check, and DNS private-IP SSRF guard."""

from __future__ import annotations

import pytest

from app.model_gateway.endpoint_policy import validate_endpoint_url
from app.model_gateway.protocols import GatewayError


def test_cloud_public_requires_allowlisted_domain_and_port_443() -> None:
    # Allowed domain resolving to public IP passes
    out = validate_endpoint_url(
        "https://api.deepseek.com/v1/",
        endpoint_class="cloud_public",
        allowed_public_domains=["api.deepseek.com", "dashscope.aliyuncs.com"],
        dns_resolver=lambda _h, _p: ["104.18.26.201"],
    )
    assert out == "https://api.deepseek.com/v1"

    # Arbitrary HTTPS domain is denied
    with pytest.raises(GatewayError, match="not in the outbound allowlist"):
        validate_endpoint_url(
            "https://evil.example.com/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["api.deepseek.com"],
            dns_resolver=lambda _h, _p: ["93.184.216.34"],
        )

    # Suffix lookalike domain is denied
    with pytest.raises(GatewayError, match="not in the outbound allowlist"):
        validate_endpoint_url(
            "https://api.deepseek.com.attacker.tld/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["api.deepseek.com"],
            dns_resolver=lambda _h, _p: ["93.184.216.34"],
        )

    # Non-443 port is denied
    with pytest.raises(GatewayError, match="port 443"):
        validate_endpoint_url(
            "https://api.deepseek.com:8443/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["api.deepseek.com"],
            dns_resolver=lambda _h, _p: ["104.18.26.201"],
        )

    # Direct public IP literal is denied for cloud_public
    with pytest.raises(GatewayError, match="Direct IP targets"):
        validate_endpoint_url(
            "https://8.8.8.8/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["api.deepseek.com"],
            dns_resolver=lambda _h, _p: ["8.8.8.8"],
        )


@pytest.mark.parametrize(
    "resolved_ip",
    [
        "127.0.0.1",
        "10.0.0.15",
        "172.16.5.4",
        "192.168.1.20",
        "169.254.169.254",
        "::1",
        "::ffff:10.0.0.8",
        "::ffff:127.0.0.1",
    ],
)
def test_cloud_public_blocks_dns_resolving_to_private_or_reserved_ips(resolved_ip: str) -> None:
    with pytest.raises(GatewayError, match="private/reserved IP"):
        validate_endpoint_url(
            "https://api.deepseek.com/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["api.deepseek.com"],
            dns_resolver=lambda _h, _p: [resolved_ip],
        )


def test_cloud_public_fails_closed_on_dns_error_and_intranet_allowlist() -> None:
    def _broken_dns(_h: str, _p: int) -> list[str]:
        raise OSError("Name or service not known")

    with pytest.raises(GatewayError, match="DNS resolution failed"):
        validate_endpoint_url(
            "https://api.deepseek.com/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["api.deepseek.com"],
            dns_resolver=_broken_dns,
        )

    assert (
        validate_endpoint_url(
            "http://10.0.0.5:11434/",
            endpoint_class="intranet",
            allowed_intranet_hosts=["10.0.0.5:11434"],
        )
        == "http://10.0.0.5:11434"
    )
    with pytest.raises(GatewayError, match="exact allowlist"):
        validate_endpoint_url(
            "http://10.0.0.5:11435/",
            endpoint_class="intranet",
            allowed_intranet_hosts=["10.0.0.5:11434"],
        )


def test_cloud_public_proxy_fake_ip_only_allowed_in_dev_flag() -> None:
    # Default allow_proxy_fake_ip=False blocks 198.18.0.0/15 (production/staging safety)
    with pytest.raises(GatewayError, match="private/reserved IP"):
        validate_endpoint_url(
            "https://dashscope.aliyuncs.com/compatible-mode/v1",
            endpoint_class="cloud_public",
            allowed_public_domains=["dashscope.aliyuncs.com"],
            dns_resolver=lambda _h, _p: ["198.18.0.133"],
        )

    # With allow_proxy_fake_ip=True, 198.18.0.x is allowed for allowlisted public domains
    out = validate_endpoint_url(
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        endpoint_class="cloud_public",
        allowed_public_domains=["dashscope.aliyuncs.com"],
        dns_resolver=lambda _h, _p: ["198.18.0.133"],
        allow_proxy_fake_ip=True,
    )
    assert out == "https://dashscope.aliyuncs.com/compatible-mode/v1"

    # Real private/loopback/metadata IPs stay blocked even when allow_proxy_fake_ip=True
    for bad_ip in ("127.0.0.1", "10.0.0.1", "169.254.169.254"):
        with pytest.raises(GatewayError, match="private/reserved IP"):
            validate_endpoint_url(
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
                endpoint_class="cloud_public",
                allowed_public_domains=["dashscope.aliyuncs.com"],
                dns_resolver=lambda _h, _p, ip=bad_ip: [ip],
                allow_proxy_fake_ip=True,
            )
