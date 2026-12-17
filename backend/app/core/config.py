"""Application configuration with production safety validation."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ROOT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"

_INSECURE_JWT_MARKERS: tuple[str, ...] = (
    "dev-only",
    "change-before",
    "changeme",
    "default-secret",
    "test-secret",
)


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(_ROOT_ENV_FILE, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "staging", "production"] = "development"
    log_level: str = "INFO"

    database_url: str = (
        "postgresql+asyncpg://automind_api:automind_api_dev_pwd@localhost:5432/automind"
    )
    migrator_database_url: str = (
        "postgresql+asyncpg://automind_migrator:automind_migrator_dev_pwd@localhost:5432/automind"
    )
    worker_database_url: str = (
        "postgresql+asyncpg://automind_worker:automind_worker_dev_pwd@localhost:5432/automind"
    )
    analytics_database_url: str = ""

    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "automind_s3_dev"
    s3_secret_key: str = "automind_s3_dev_secret"
    s3_bucket: str = "automind-dev-private"
    s3_region: str = "us-east-1"

    malware_scanner: Literal["noop", "clamav"] = "noop"
    clamav_host: str = "clamav"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 30.0
    model_provider: Literal["fake", "deepseek", "qwen", "ollama", "openai_compatible"] = "fake"

    # Optional provider credentials (never expose in repr)
    deepseek_api_key: str = Field(default="", repr=False)
    qwen_api_key: str = Field(default="", repr=False)
    openai_api_key: str = Field(default="", repr=False)

    # Enterprise OIDC / SSO settings
    oidc_enabled: bool = False
    oidc_provider_name: str = "corp_sso"
    oidc_display_name: str = "企业单点登录 (SSO / OIDC)"
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = Field(default="", repr=False)
    oidc_authorize_url: str = ""
    oidc_token_url: str = ""
    oidc_jwks_url: str = ""
    oidc_jwks_json: str = ""
    oidc_hs256_secret: str = Field(default="", repr=False)
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid email profile"

    jwt_active_kid: str = "dev-k1"
    jwt_secret_key: str = "dev-only-change-before-pilot-minimum-32bytes"
    jwt_previous_secrets: dict[str, str] = {}
    jwt_issuer: str = "automind-auth"
    jwt_audience: str = "automind-api"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 7 * 24 * 3600
    refresh_cookie_name: str = "automind_refresh_token"
    allowed_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
        "http://localhost:28080",
        "http://127.0.0.1:28080",
        "http://testserver",
    ]
    login_lock_threshold: int = 5
    login_lock_seconds: int = 900
    allowed_intranet_model_hosts: Annotated[list[str], NoDecode] = []
    allowed_public_model_domains: Annotated[list[str], NoDecode] = [
        "api.deepseek.com",
        "dashscope.aliyuncs.com",
        "api.openai.com",
    ]
    allow_dev_proxy_fake_ip: bool = True
    dr_ledger_path: str = ""

    ocr_enabled: bool = False
    ocr_provider: Literal["disabled", "mock", "http_paddle", "qwen_vl"] = "disabled"
    ocr_endpoint_url: str = ""
    ocr_model_name: str = "qwen-vl-ocr"
    ocr_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    ocr_max_pages: int = 20
    ocr_render_dpi: int = 180
    ocr_min_confidence: float = 0.85
    ocr_timeout_seconds: float = 45.0

    @field_validator("allowed_public_model_domains", "allowed_intranet_model_hosts", mode="before")
    @classmethod
    def _parse_csv_hosts(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if stripped.startswith("["):
                import json

                return json.loads(stripped)
            return [item.strip() for item in stripped.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def validate_production_guards(self) -> Settings:
        """Normalize derived URLs and disallow insecure dev shortcuts in prod/staging."""
        if not self.analytics_database_url.strip():
            parts = urlsplit(self.database_url)
            host = parts.hostname or "localhost"
            netloc = f"automind_analytics_ro:automind_analytics_ro_dev_pwd@{host}"
            if parts.port is not None:
                netloc = f"{netloc}:{parts.port}"
            self.analytics_database_url = urlunsplit(
                (parts.scheme, netloc, parts.path or "/automind", parts.query, parts.fragment)
            )
        if self.app_env == "production" and self.malware_scanner == "noop":
            raise ValueError("MALWARE_SCANNER=noop is forbidden when APP_ENV=production")
        if self.app_env in ("production", "staging"):
            secrets_to_check = [("JWT_SECRET_KEY", self.jwt_secret_key)]
            for kid, prev in self.jwt_previous_secrets.items():
                secrets_to_check.append((f"JWT_PREVIOUS_SECRETS[{kid}]", prev))
            for label, secret in secrets_to_check:
                stripped = secret.strip()
                lowered = stripped.lower()
                if len(stripped) < 32:
                    raise ValueError(
                        f"{label} must be at least 32 characters in {self.app_env}"
                    )
                if any(marker in lowered for marker in _INSECURE_JWT_MARKERS):
                    raise ValueError(
                        f"Default/development {label} is forbidden in {self.app_env}"
                    )
        return self

    @property
    def allow_proxy_fake_ip_dns(self) -> bool:
        """Allow RFC 2544 local proxy TUN DNS IPs (198.18.0.0/15) only in development."""
        return self.app_env == "development" and self.allow_dev_proxy_fake_ip

    def all_jwt_keys(self) -> dict[str, str]:
        """Return mapping of kid -> secret for smooth key rotation."""
        keys = dict(self.jwt_previous_secrets)
        keys[self.jwt_active_kid] = self.jwt_secret_key
        return keys


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
