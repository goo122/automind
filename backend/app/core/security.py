"""Argon2id password hashing, JWT (kid) issuance/verification, and token utilities."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

from app.core.errors import AppError

_PASSWORD_HASHER = PasswordHasher(
    time_cost=2,
    memory_cost=65536,
    parallelism=2,
)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _PASSWORD_HASHER.verify(password_hash, plain_password)
    except VerifyMismatchError:
        return False


def generate_opaque_token() -> str:
    """Generate a high-entropy URL-safe opaque token."""
    return secrets.token_urlsafe(48)


def hash_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an opaque refresh or CSRF token."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


def normalize_email(email: str) -> str:
    """Normalize email address for case-insensitive uniqueness and lookup."""
    return email.strip().lower()


@dataclass(frozen=True)
class AccessTokenClaims:
    """Validated claims extracted from an access JWT."""

    user_id: UUID
    session_id: UUID
    jti: str


def issue_access_token(
    *,
    user_id: UUID,
    session_id: UUID,
    kid: str,
    secret: str,
    issuer: str,
    audience: str,
    ttl_seconds: int,
) -> str:
    """Issue short-lived HS256 JWT carrying kid header and session sid."""
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "sid": str(session_id),
        "iss": issuer,
        "aud": audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, secret, algorithm="HS256", headers={"kid": kid})


def decode_access_token(
    token: str,
    *,
    keys_by_kid: dict[str, str],
    issuer: str,
    audience: str,
) -> AccessTokenClaims:
    """Verify signature by kid, issuer, audience, and expiration."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AppError(
            status_code=401,
            code="SESSION_EXPIRED",
            message="Invalid access token header",
        ) from exc

    kid = header.get("kid")
    if not isinstance(kid, str) or kid not in keys_by_kid:
        raise AppError(
            status_code=401,
            code="SESSION_EXPIRED",
            message="Unknown token signing key",
        )

    try:
        payload = jwt.decode(
            token,
            keys_by_kid[kid],
            algorithms=["HS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["sub", "sid", "iss", "aud", "exp", "jti"]},
        )
        return AccessTokenClaims(
            user_id=UUID(str(payload["sub"])),
            session_id=UUID(str(payload["sid"])),
            jti=str(payload["jti"]),
        )
    except (jwt.PyJWTError, ValueError, KeyError) as exc:
        raise AppError(
            status_code=401,
            code="SESSION_EXPIRED",
            message="Access token is expired or invalid",
        ) from exc
