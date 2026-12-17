"""Pydantic schemas for authentication, sessions, and platform user management."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class UserSummary(BaseModel):
    """Public user summary returned in auth and platform responses."""

    id: UUID
    email: str
    username: str
    status: str
    revision: int
    created_at: datetime


class TenantSummary(BaseModel):
    """Tenant membership summary returned in /auth/me and /tenants."""

    id: UUID
    slug: str
    name: str
    status: str
    role: str
    revision: int
    created_at: datetime


class LoginRequest(BaseModel):
    """Email + password login payload."""

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=256)


class AuthTokenData(BaseModel):
    """Access token and CSRF token returned after login or refresh."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    csrf_token: str
    user: UserSummary


class MeData(BaseModel):
    """Current authenticated user profile and authorized tenant list."""

    user: UserSummary
    is_platform_admin: bool
    tenants: list[TenantSummary]


class ChangePasswordRequest(BaseModel):
    """Self-service password change request."""

    old_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class PlatformCreateUserRequest(BaseModel):
    """Platform-admin user creation request."""

    email: str = Field(min_length=3, max_length=255)
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=8, max_length=256)


class PlatformUpdateUserRequest(BaseModel):
    """Platform-admin global user enable/disable request."""

    status: Literal["active", "disabled"]


class OidcConfigData(BaseModel):
    """Public OIDC discovery metadata for the login screen."""

    enabled: bool
    provider_name: str
    display_name: str


class OidcAuthorizeData(BaseModel):
    """Authorization redirect URL and transient state identifier."""

    authorization_url: str
    state: str


class OidcCallbackRequest(BaseModel):
    """OIDC callback payload submitting authorization code or verified ID token."""

    state: str = Field(min_length=8, max_length=256)
    code: str | None = Field(default=None, max_length=2048)
    id_token: str | None = Field(default=None, max_length=8192)
