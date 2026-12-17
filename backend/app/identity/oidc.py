"""Enterprise OIDC / SSO PKCE flow, state signing, code exchange, and ID token verification."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

import jwt
from jwt import PyJWK, PyJWKClient

from app.core.config import Settings
from app.core.errors import AppError

OIDC_STATE_COOKIE_NAME = "automind_oidc_state"
_OIDC_STATE_TTL_SECONDS = 300


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject HTTP redirects during server-side OIDC token/JWKS fetches (SSRF defense)."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        _ = (req, fp, code, msg, headers, newurl)
        raise AppError(
            status_code=502,
            code="OIDC_UPSTREAM_ERROR",
            message="OIDC upstream redirect is forbidden",
        )


@dataclass(frozen=True)
class OidcIdentityClaims:
    """Verified OIDC identity assertion."""

    issuer: str
    subject: str
    email: str | None


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def resolve_oidc_redirect_uri(settings: Settings, request_origin: str | None = None) -> str:
    """Resolve configured callback URI or fallback to allowed origin /login."""
    if settings.oidc_redirect_uri.strip():
        return settings.oidc_redirect_uri.strip()
    if request_origin and request_origin.strip():
        return f"{request_origin.strip().rstrip('/')}/login"
    return "http://127.0.0.1:28080/login"


def encode_oidc_state(
    settings: Settings,
    *,
    state: str,
    nonce: str,
    code_verifier: str,
    redirect_uri: str,
) -> str:
    """Sign transient OIDC state cookie with HS256 to prevent CSRF/replay."""
    now = int(time.time())
    payload = {
        "state": state,
        "nonce": nonce,
        "code_verifier": code_verifier,
        "redirect_uri": redirect_uri,
        "iat": now,
        "exp": now + _OIDC_STATE_TTL_SECONDS,
        "iss": settings.jwt_issuer,
        "aud": "automind-oidc-state",
    }
    return str(jwt.encode(payload, settings.jwt_secret_key, algorithm="HS256"))


def decode_oidc_state(settings: Settings, token: str | None) -> dict[str, str]:
    """Verify and decode transient OIDC state cookie."""
    if not token:
        raise AppError(
            status_code=401,
            code="INVALID_OIDC_STATE",
            message="Missing OIDC state cookie",
        )
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience="automind-oidc-state",
        )
    except jwt.PyJWTError as exc:
        raise AppError(
            status_code=401,
            code="INVALID_OIDC_STATE",
            message="OIDC state is invalid or expired",
        ) from exc

    return {
        "state": str(raw.get("state") or ""),
        "nonce": str(raw.get("nonce") or ""),
        "code_verifier": str(raw.get("code_verifier") or ""),
        "redirect_uri": str(raw.get("redirect_uri") or ""),
    }


def build_oidc_authorize_url(
    settings: Settings,
    *,
    request_origin: str | None = None,
) -> tuple[str, str, str]:
    """Build OIDC authorization redirect URL and corresponding signed state cookie."""
    if not settings.oidc_enabled:
        raise AppError(
            status_code=404,
            code="OIDC_DISABLED",
            message="Enterprise OIDC SSO is disabled",
        )
    if not settings.oidc_authorize_url.strip() or not settings.oidc_client_id.strip():
        raise AppError(
            status_code=503,
            code="OIDC_MISCONFIGURED",
            message="OIDC authorize URL or client ID is missing",
        )

    state = secrets.token_urlsafe(24)
    nonce = secrets.token_urlsafe(24)
    verifier, challenge = generate_pkce_pair()
    redirect_uri = resolve_oidc_redirect_uri(settings, request_origin=request_origin)

    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": settings.oidc_client_id.strip(),
            "redirect_uri": redirect_uri,
            "scope": settings.oidc_scopes.strip() or "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
    )
    sep = "&" if "?" in settings.oidc_authorize_url else "?"
    auth_url = f"{settings.oidc_authorize_url.strip()}{sep}{params}"
    cookie_token = encode_oidc_state(
        settings,
        state=state,
        nonce=nonce,
        code_verifier=verifier,
        redirect_uri=redirect_uri,
    )
    return auth_url, state, cookie_token


def _exchange_code_sync(
    *,
    token_url: str,
    client_id: str,
    client_secret: str,
    code: str,
    code_verifier: str,
    redirect_uri: str,
) -> str:
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": client_id,
        "code_verifier": code_verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret

    body = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        token_url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirectHandler())
    try:
        with opener.open(req, timeout=10.0) as resp:
            raw_json = json.loads(resp.read().decode("utf-8"))
    except AppError:
        raise
    except urllib.error.HTTPError as exc:
        raise AppError(
            status_code=502,
            code="OIDC_TOKEN_EXCHANGE_FAILED",
            message=f"OIDC token endpoint returned HTTP {exc.code}",
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise AppError(
            status_code=502,
            code="OIDC_TOKEN_EXCHANGE_FAILED",
            message="Failed to reach OIDC token endpoint",
        ) from exc

    id_token = str(raw_json.get("id_token") or "").strip()
    if not id_token:
        raise AppError(
            status_code=502,
            code="OIDC_TOKEN_EXCHANGE_FAILED",
            message="OIDC token response did not contain an id_token",
        )
    return id_token


async def exchange_oidc_code(
    settings: Settings,
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
) -> str:
    """Exchange OIDC authorization code for an ID token using stdlib HTTP client."""
    if not settings.oidc_token_url.strip():
        raise AppError(
            status_code=503,
            code="OIDC_MISCONFIGURED",
            message="OIDC token endpoint is not configured",
        )
    return await asyncio.to_thread(
        _exchange_code_sync,
        token_url=settings.oidc_token_url.strip(),
        client_id=settings.oidc_client_id.strip(),
        client_secret=settings.oidc_client_secret.strip(),
        code=code,
        code_verifier=code_verifier,
        redirect_uri=redirect_uri,
    )


def _decode_with_static_jwks(
    jwks_json: str,
    id_token: str,
    *,
    issuer: str,
    audience: str,
) -> dict[str, Any]:
    try:
        jwks_data = json.loads(jwks_json)
        header = jwt.get_unverified_header(id_token)
    except Exception as exc:  # noqa: BLE001
        raise AppError(
            status_code=401,
            code="INVALID_ID_TOKEN",
            message="Malformed OIDC id_token or static JWKS",
        ) from exc

    keys = jwks_data.get("keys") if isinstance(jwks_data, dict) else None
    if not isinstance(keys, list) or not keys:
        raise AppError(
            status_code=503,
            code="OIDC_MISCONFIGURED",
            message="OIDC static JWKS contains no keys",
        )

    kid = header.get("kid")
    selected_dict: dict[str, Any] | None = None
    for entry in keys:
        if isinstance(entry, dict) and (kid is None or entry.get("kid") == kid):
            selected_dict = entry
            break
    if selected_dict is None:
        raise AppError(
            status_code=401,
            code="INVALID_ID_TOKEN",
            message="No matching JWKS key for id_token kid",
        )

    signing_key = PyJWK.from_dict(selected_dict)
    alg = str(header.get("alg") or selected_dict.get("alg") or "RS256")
    return dict(
        jwt.decode(
            id_token,
            signing_key.key,
            algorithms=[alg],
            issuer=issuer,
            audience=audience,
        )
    )


def _verify_id_token_sync(
    settings: Settings,
    *,
    id_token: str,
    expected_nonce: str,
) -> OidcIdentityClaims:
    issuer = settings.oidc_issuer.strip()
    audience = settings.oidc_client_id.strip()
    if not issuer or not audience:
        raise AppError(
            status_code=503,
            code="OIDC_MISCONFIGURED",
            message="OIDC issuer or client ID is not configured",
        )

    try:
        if settings.oidc_jwks_json.strip():
            claims = _decode_with_static_jwks(
                settings.oidc_jwks_json.strip(),
                id_token,
                issuer=issuer,
                audience=audience,
            )
        elif settings.oidc_jwks_url.strip():
            jwk_client = PyJWKClient(settings.oidc_jwks_url.strip(), timeout=8)
            signing_key = jwk_client.get_signing_key_from_jwt(id_token)
            header = jwt.get_unverified_header(id_token)
            alg = str(header.get("alg") or "RS256")
            claims = dict(
                jwt.decode(
                    id_token,
                    signing_key.key,
                    algorithms=[alg],
                    issuer=issuer,
                    audience=audience,
                )
            )
        elif settings.oidc_hs256_secret.strip():
            claims = dict(
                jwt.decode(
                    id_token,
                    settings.oidc_hs256_secret.strip(),
                    algorithms=["HS256"],
                    issuer=issuer,
                    audience=audience,
                )
            )
        else:
            raise AppError(
                status_code=503,
                code="OIDC_MISCONFIGURED",
                message="OIDC verification key (JWKS or HS256 secret) is not configured",
            )
    except AppError:
        raise
    except jwt.PyJWTError as exc:
        raise AppError(
            status_code=401,
            code="INVALID_ID_TOKEN",
            message="OIDC id_token verification failed",
        ) from exc

    token_nonce = str(claims.get("nonce") or "")
    if not expected_nonce or token_nonce != expected_nonce:
        raise AppError(
            status_code=401,
            code="INVALID_ID_TOKEN",
            message="OIDC nonce mismatch",
        )

    subject = str(claims.get("sub") or "").strip()
    if not subject:
        raise AppError(
            status_code=401,
            code="INVALID_ID_TOKEN",
            message="OIDC id_token missing subject",
        )
    email = str(claims["email"]).strip() if claims.get("email") else None
    return OidcIdentityClaims(
        issuer=str(claims.get("iss") or issuer),
        subject=subject,
        email=email,
    )


async def verify_oidc_id_token(
    settings: Settings,
    *,
    id_token: str,
    expected_nonce: str,
) -> OidcIdentityClaims:
    """Verify OIDC ID token signature, issuer, audience, expiry, and nonce."""
    return await asyncio.to_thread(
        _verify_id_token_sync,
        settings,
        id_token=id_token,
        expected_nonce=expected_nonce,
    )
