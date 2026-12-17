"""Tests for production & staging safety configuration and scanner guards."""

from __future__ import annotations

import pytest

from app.core.config import Settings
from app.knowledge.protocols import NoopMalwareScanner

_STRONG_SECRET = "prod-strong-jwt-signing-key-32bytes-minimum-2026"
_STRONG_PREV = "prev-strong-jwt-signing-key-32bytes-minimum-2025"


def test_production_forbids_noop_scanner_and_weak_jwt_secret() -> None:
    with pytest.raises(ValueError, match="MALWARE_SCANNER=noop"):
        Settings(
            _env_file=None,  # type: ignore[arg-type]
            app_env="production",
            malware_scanner="noop",
            jwt_secret_key=_STRONG_SECRET,
        )

    for bad_secret in (
        "dev-only-change-before-pilot-minimum-32bytes",
        "dev-only-change-before-pilot",
        "short-secret",
    ):
        with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
            Settings(
                _env_file=None,  # type: ignore[arg-type]
                app_env="production",
                malware_scanner="clamav",
                jwt_secret_key=bad_secret,
            )

    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        Settings(
            _env_file=None,  # type: ignore[arg-type]
            app_env="staging",
            malware_scanner="clamav",
            jwt_secret_key="dev-only-change-before-pilot",
        )

    with pytest.raises(ValueError, match="JWT_PREVIOUS_SECRETS"):
        Settings(
            _env_file=None,  # type: ignore[arg-type]
            app_env="production",
            malware_scanner="clamav",
            jwt_secret_key=_STRONG_SECRET,
            jwt_previous_secrets={"old": "dev-only-previous-key-32bytes-minimum"},
        )

    prod_ok = Settings(
        _env_file=None,  # type: ignore[arg-type]
        app_env="production",
        malware_scanner="clamav",
        jwt_secret_key=_STRONG_SECRET,
        jwt_previous_secrets={"old": _STRONG_PREV},
    )
    assert prod_ok.app_env == "production"


def test_settings_parses_csv_public_model_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    s = Settings(
        _env_file=None,  # type: ignore[arg-type]
        allowed_public_model_domains="api.deepseek.com, dashscope.aliyuncs.com",  # type: ignore[arg-type]
    )
    assert s.allowed_public_model_domains == ["api.deepseek.com", "dashscope.aliyuncs.com"]

    monkeypatch.setenv(
        "ALLOWED_PUBLIC_MODEL_DOMAINS",
        "api.deepseek.com,dashscope.aliyuncs.com,api.openai.com",
    )
    s_env = Settings(_env_file=None)  # type: ignore[arg-type]
    assert s_env.allowed_public_model_domains == [
        "api.deepseek.com",
        "dashscope.aliyuncs.com",
        "api.openai.com",
    ]


async def test_noop_scanner_guard() -> None:
    with pytest.raises(RuntimeError):
        NoopMalwareScanner(app_env="production")

    dev_scanner = NoopMalwareScanner(app_env="development")
    assert await dev_scanner.scan_object("doc/key", "v1") == "clean"
