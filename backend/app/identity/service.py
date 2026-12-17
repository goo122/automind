"""Authentication, refresh rotation, and platform user lifecycle services."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.security import (
    generate_opaque_token,
    hash_password,
    hash_token,
    issue_access_token,
    normalize_email,
    verify_password,
)
from app.dr.service import record_ledger_in_session
from app.identity.schemas import (
    AuthTokenData,
    MeData,
    PlatformCreateUserRequest,
    PlatformUpdateUserRequest,
    TenantSummary,
    UserSummary,
)


async def _record_security_event(
    session: AsyncSession,
    *,
    tenant_id: UUID | None,
    project_id: UUID | None,
    actor_id: UUID | None,
    action: str,
    resource_type: str,
    resource_id: UUID | None,
    result: str,
    request_id: str,
    metadata: dict[str, object] | None = None,
) -> None:
    await session.execute(
        text(
            "SELECT public.app_record_security_event("
            ":tenant_id, :project_id, :actor_id, :action, "
            ":resource_type, :resource_id, :result, :request_id, CAST(:metadata AS jsonb)"
            ")"
        ),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "actor_id": actor_id,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "result": result,
            "request_id": request_id,
            "metadata": json.dumps(metadata or {}),
        },
    )


class IdentityService:
    """Service handling local login, refresh rotation, logout, password change, and users."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._settings = settings

    async def login(
        self,
        *,
        email: str,
        password: str,
        request_id: str,
    ) -> tuple[AuthTokenData, str]:
        """Authenticate local identity, persist lockout/audit state, and issue tokens."""
        email_norm = normalize_email(email)
        pending_error: AppError | None = None
        token_data: AuthTokenData | None = None
        raw_refresh: str | None = None

        # Transaction exits cleanly on security failures so counters & audit logs ALWAYS commit
        async with ScopedUnitOfWork(self._session_factory) as uow:
            row = (
                await uow.session.execute(
                    text(
                        "SELECT * FROM public.app_lookup_identity_for_login('local', 'local', :sub)"
                    ),
                    {"sub": email_norm},
                )
            ).mappings().first()

            if row is None:
                await _record_security_event(
                    uow.session,
                    tenant_id=None,
                    project_id=None,
                    actor_id=None,
                    action="auth.login",
                    resource_type="user",
                    resource_id=None,
                    result="failed",
                    request_id=request_id,
                    metadata={"reason": "unknown_identity"},
                )
                pending_error = AppError(
                    status_code=401,
                    code="INVALID_CREDENTIALS",
                    message="Invalid email or password",
                )
            else:
                user_id = UUID(str(row["user_id"]))
                locked_until: datetime | None = row["locked_until"]
                now = datetime.now(UTC)

                if locked_until is not None and locked_until > now:
                    await _record_security_event(
                        uow.session,
                        tenant_id=None,
                        project_id=None,
                        actor_id=user_id,
                        action="auth.login",
                        resource_type="user",
                        resource_id=user_id,
                        result="denied",
                        request_id=request_id,
                        metadata={"reason": "account_locked"},
                    )
                    pending_error = AppError(
                        status_code=403,
                        code="ACCOUNT_LOCKED",
                        message="Account temporarily locked due to repeated failed logins",
                        details={"locked_until": locked_until.isoformat()},
                    )
                elif row["user_status"] != "active" or row["identity_status"] != "active":
                    await _record_security_event(
                        uow.session,
                        tenant_id=None,
                        project_id=None,
                        actor_id=user_id,
                        action="auth.login",
                        resource_type="user",
                        resource_id=user_id,
                        result="denied",
                        request_id=request_id,
                        metadata={"reason": "user_disabled"},
                    )
                    pending_error = AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Account is disabled",
                    )
                elif not verify_password(password, str(row["password_hash"] or "")):
                    attempt_row = (
                        await uow.session.execute(
                            text(
                                "SELECT * FROM public.app_record_login_attempt("
                                ":uid, false, :threshold, :lock_sec)"
                            ),
                            {
                                "uid": user_id,
                                "threshold": self._settings.login_lock_threshold,
                                "lock_sec": self._settings.login_lock_seconds,
                            },
                        )
                    ).mappings().first()
                    await _record_security_event(
                        uow.session,
                        tenant_id=None,
                        project_id=None,
                        actor_id=user_id,
                        action="auth.login",
                        resource_type="user",
                        resource_id=user_id,
                        result="failed",
                        request_id=request_id,
                        metadata={"reason": "bad_password"},
                    )
                    if attempt_row is not None and attempt_row["locked_until"] is not None:
                        pending_error = AppError(
                            status_code=403,
                            code="ACCOUNT_LOCKED",
                            message="Account temporarily locked due to repeated failed logins",
                            details={"locked_until": attempt_row["locked_until"].isoformat()},
                        )
                    else:
                        pending_error = AppError(
                            status_code=401,
                            code="INVALID_CREDENTIALS",
                            message="Invalid email or password",
                        )
                else:
                    token_data, raw_refresh = await self._issue_session_for_user(
                        uow.session,
                        user_id=user_id,
                        action="auth.login",
                        request_id=request_id,
                    )

        if pending_error is not None:
            raise pending_error
        assert token_data is not None and raw_refresh is not None
        return token_data, raw_refresh

    async def _issue_session_for_user(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        action: str,
        request_id: str,
    ) -> tuple[AuthTokenData, str]:
        now = datetime.now(UTC)
        await session.execute(
            text("SELECT * FROM public.app_record_login_attempt(:uid, true, 5, 900)"),
            {"uid": user_id},
        )
        raw_refresh = generate_opaque_token()
        raw_csrf = generate_opaque_token()
        family_id = uuid4()
        expires_at = now + timedelta(seconds=self._settings.refresh_token_ttl_seconds)

        session_id_val = (
            await session.execute(
                text("SELECT public.app_create_auth_session(:uid, :fid, :th, :ch, :exp)"),
                {
                    "uid": user_id,
                    "fid": family_id,
                    "th": hash_token(raw_refresh),
                    "ch": hash_token(raw_csrf),
                    "exp": expires_at,
                },
            )
        ).scalar_one()
        session_id = UUID(str(session_id_val))

        await session.execute(
            text("SELECT set_config('app.user_id', :uid, true)"),
            {"uid": str(user_id)},
        )
        user_row = (
            await session.execute(
                text(
                    "SELECT id, email_norm, username, status, revision, created_at "
                    "FROM public.users WHERE id = :uid"
                ),
                {"uid": user_id},
            )
        ).mappings().one()

        user_summary = UserSummary(
            id=UUID(str(user_row["id"])),
            email=str(user_row["email_norm"]),
            username=str(user_row["username"]),
            status=str(user_row["status"]),
            revision=int(user_row["revision"]),
            created_at=user_row["created_at"],
        )
        await _record_security_event(
            session,
            tenant_id=None,
            project_id=None,
            actor_id=user_id,
            action=action,
            resource_type="auth_session",
            resource_id=session_id,
            result="succeeded",
            request_id=request_id,
        )
        access_token = issue_access_token(
            user_id=user_id,
            session_id=session_id,
            kid=self._settings.jwt_active_kid,
            secret=self._settings.jwt_secret_key,
            issuer=self._settings.jwt_issuer,
            audience=self._settings.jwt_audience,
            ttl_seconds=self._settings.access_token_ttl_seconds,
        )
        token_data = AuthTokenData(
            access_token=access_token,
            expires_in=self._settings.access_token_ttl_seconds,
            csrf_token=raw_csrf,
            user=user_summary,
        )
        return token_data, raw_refresh

    async def login_with_oidc(
        self,
        *,
        issuer: str,
        subject: str,
        request_id: str,
    ) -> tuple[AuthTokenData, str]:
        """Authenticate external OIDC subject mapped in user_identities and issue tokens."""
        pending_error: AppError | None = None
        token_data: AuthTokenData | None = None
        raw_refresh: str | None = None

        async with ScopedUnitOfWork(self._session_factory) as uow:
            row = (
                await uow.session.execute(
                    text("SELECT * FROM public.app_lookup_identity_for_login('oidc', :iss, :sub)"),
                    {"iss": issuer, "sub": subject},
                )
            ).mappings().first()

            if row is None:
                await _record_security_event(
                    uow.session,
                    tenant_id=None,
                    project_id=None,
                    actor_id=None,
                    action="auth.oidc_login",
                    resource_type="user",
                    resource_id=None,
                    result="failed",
                    request_id=request_id,
                    metadata={"reason": "unmapped_oidc_identity"},
                )
                pending_error = AppError(
                    status_code=403,
                    code="OIDC_IDENTITY_UNMAPPED",
                    message="OIDC account is not bound to an active AutoMind user",
                )
            else:
                user_id = UUID(str(row["user_id"]))
                if row["user_status"] != "active" or row["identity_status"] != "active":
                    await _record_security_event(
                        uow.session,
                        tenant_id=None,
                        project_id=None,
                        actor_id=user_id,
                        action="auth.oidc_login",
                        resource_type="user",
                        resource_id=user_id,
                        result="denied",
                        request_id=request_id,
                        metadata={"reason": "user_disabled"},
                    )
                    pending_error = AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Account is disabled",
                    )
                else:
                    token_data, raw_refresh = await self._issue_session_for_user(
                        uow.session,
                        user_id=user_id,
                        action="auth.oidc_login",
                        request_id=request_id,
                    )

        if pending_error is not None:
            raise pending_error
        assert token_data is not None and raw_refresh is not None
        return token_data, raw_refresh

    async def refresh(
        self,
        *,
        raw_refresh_token: str | None,
        csrf_header: str | None,
        request_id: str,
    ) -> tuple[AuthTokenData, str]:
        """Rotate refresh token, commit family revocation on reuse, and enforce CSRF."""
        if not raw_refresh_token:
            raise AppError(
                status_code=401,
                code="SESSION_EXPIRED",
                message="Refresh token cookie is missing",
            )

        token_hash = hash_token(raw_refresh_token)
        now = datetime.now(UTC)
        pending_error: AppError | None = None
        rotated_user_id: UUID | None = None
        new_session_id: UUID | None = None
        new_refresh: str | None = None
        new_csrf: str | None = None

        async with ScopedUnitOfWork(self._session_factory) as uow:
            sess = (
                await uow.session.execute(
                    text("SELECT * FROM public.app_lookup_refresh_session(:th)"),
                    {"th": token_hash},
                )
            ).mappings().first()

            if sess is None:
                pending_error = AppError(
                    status_code=401,
                    code="SESSION_EXPIRED",
                    message="Invalid refresh session",
                )
            else:
                user_id = UUID(str(sess["user_id"]))
                family_id = UUID(str(sess["family_id"]))
                session_id = UUID(str(sess["session_id"]))

                if sess["rotated_at"] is not None or sess["revoked_at"] is not None:
                    await uow.session.execute(
                        text("SELECT public.app_revoke_session_family(:fid)"),
                        {"fid": family_id},
                    )
                    await _record_security_event(
                        uow.session,
                        tenant_id=None,
                        project_id=None,
                        actor_id=user_id,
                        action="auth.refresh_reuse_detected",
                        resource_type="auth_session",
                        resource_id=session_id,
                        result="denied",
                        request_id=request_id,
                        metadata={"family_id": str(family_id)},
                    )
                    pending_error = AppError(
                        status_code=401,
                        code="SESSION_EXPIRED",
                        message="Refresh token reuse detected; session family revoked",
                    )
                elif sess["expires_at"] <= now or sess["user_status"] != "active":
                    pending_error = AppError(
                        status_code=401,
                        code="SESSION_EXPIRED",
                        message="Refresh session expired or user disabled",
                    )
                elif not csrf_header or hash_token(csrf_header) != str(sess["csrf_token_hash"]):
                    pending_error = AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Invalid or missing X-CSRF-Token",
                    )
                else:
                    new_refresh = generate_opaque_token()
                    new_csrf = generate_opaque_token()
                    new_expires = now + timedelta(
                        seconds=self._settings.refresh_token_ttl_seconds
                    )
                    new_session_id_val = (
                        await uow.session.execute(
                            text(
                                "SELECT public.app_rotate_auth_session(:old_id, :nth, :nch, :nexp)"
                            ),
                            {
                                "old_id": session_id,
                                "nth": hash_token(new_refresh),
                                "nch": hash_token(new_csrf),
                                "nexp": new_expires,
                            },
                        )
                    ).scalar_one()

                    if new_session_id_val is None:
                        await uow.session.execute(
                            text("SELECT public.app_revoke_session_family(:fid)"),
                            {"fid": family_id},
                        )
                        pending_error = AppError(
                            status_code=401,
                            code="SESSION_EXPIRED",
                            message="Refresh session could not be rotated",
                        )
                    else:
                        rotated_user_id = user_id
                        new_session_id = UUID(str(new_session_id_val))

        if pending_error is not None:
            raise pending_error
        assert (
            rotated_user_id is not None
            and new_session_id is not None
            and new_refresh is not None
            and new_csrf is not None
        )

        async with ScopedUnitOfWork(self._session_factory, user_id=rotated_user_id) as uow:
            user_row = (
                await uow.session.execute(
                    text(
                        "SELECT id, email_norm, username, status, revision, created_at "
                        "FROM public.users WHERE id = :uid"
                    ),
                    {"uid": rotated_user_id},
                )
            ).mappings().one()
            user_summary = UserSummary(
                id=UUID(str(user_row["id"])),
                email=str(user_row["email_norm"]),
                username=str(user_row["username"]),
                status=str(user_row["status"]),
                revision=int(user_row["revision"]),
                created_at=user_row["created_at"],
            )

        access_token = issue_access_token(
            user_id=rotated_user_id,
            session_id=new_session_id,
            kid=self._settings.jwt_active_kid,
            secret=self._settings.jwt_secret_key,
            issuer=self._settings.jwt_issuer,
            audience=self._settings.jwt_audience,
            ttl_seconds=self._settings.access_token_ttl_seconds,
        )
        return (
            AuthTokenData(
                access_token=access_token,
                expires_in=self._settings.access_token_ttl_seconds,
                csrf_token=new_csrf,
                user=user_summary,
            ),
            new_refresh,
        )

    async def logout(
        self,
        *,
        raw_refresh_token: str | None,
        csrf_header: str | None,
        request_id: str,
    ) -> None:
        """Revoke the current refresh session family after validating CSRF token."""
        if not raw_refresh_token:
            return
        token_hash = hash_token(raw_refresh_token)
        async with ScopedUnitOfWork(self._session_factory) as uow:
            sess = (
                await uow.session.execute(
                    text("SELECT * FROM public.app_lookup_refresh_session(:th)"),
                    {"th": token_hash},
                )
            ).mappings().first()
            if sess is None:
                return
            if not csrf_header or hash_token(csrf_header) != str(sess["csrf_token_hash"]):
                raise AppError(
                    status_code=403,
                    code="ACTION_FORBIDDEN",
                    message="Invalid or missing X-CSRF-Token",
                )
            family_id = UUID(str(sess["family_id"]))
            user_id = UUID(str(sess["user_id"]))
            await uow.session.execute(
                text("SELECT public.app_revoke_session_family(:fid)"),
                {"fid": family_id},
            )
            await _record_security_event(
                uow.session,
                tenant_id=None,
                project_id=None,
                actor_id=user_id,
                action="auth.logout",
                resource_type="auth_session",
                resource_id=UUID(str(sess["session_id"])),
                result="succeeded",
                request_id=request_id,
            )

    async def get_me(
        self,
        *,
        user_id: UUID,
        is_platform_admin: bool,
    ) -> MeData:
        """Return authenticated user profile and authorized active tenant memberships."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=user_id,
            is_platform_admin=is_platform_admin,
        ) as uow:
            user_row = (
                await uow.session.execute(
                    text(
                        "SELECT id, email_norm, username, status, revision, created_at "
                        "FROM public.users WHERE id = :uid"
                    ),
                    {"uid": user_id},
                )
            ).mappings().one()
            tenant_rows = (
                await uow.session.execute(
                    text("SELECT * FROM public.app_list_my_tenants(:uid)"),
                    {"uid": user_id},
                )
            ).mappings().all()

        return MeData(
            user=UserSummary(
                id=UUID(str(user_row["id"])),
                email=str(user_row["email_norm"]),
                username=str(user_row["username"]),
                status=str(user_row["status"]),
                revision=int(user_row["revision"]),
                created_at=user_row["created_at"],
            ),
            is_platform_admin=is_platform_admin,
            tenants=[
                TenantSummary(
                    id=UUID(str(t["id"])),
                    slug=str(t["slug"]),
                    name=str(t["name"]),
                    status=str(t["status"]),
                    role=str(t["role"]),
                    revision=int(t["revision"]),
                    created_at=t["created_at"],
                )
                for t in tenant_rows
            ],
        )

    async def change_password(
        self,
        *,
        user_id: UUID,
        current_session_id: UUID,
        payload: tuple[str, str],
        request_id: str,
    ) -> None:
        """Verify current local password, update hash, and revoke other session families."""
        old_password, new_password = payload
        async with ScopedUnitOfWork(self._session_factory, user_id=user_id) as uow:
            user_row = (
                await uow.session.execute(
                    text("SELECT email_norm FROM public.users WHERE id = :uid"),
                    {"uid": user_id},
                )
            ).mappings().one()
            ident = (
                await uow.session.execute(
                    text(
                        "SELECT * FROM public.app_lookup_identity_for_login('local', 'local', :sub)"
                    ),
                    {"sub": str(user_row["email_norm"])},
                )
            ).mappings().first()
            if ident is None or not verify_password(
                old_password, str(ident["password_hash"] or "")
            ):
                raise AppError(
                    status_code=401,
                    code="INVALID_CREDENTIALS",
                    message="Current password is incorrect",
                )

            sess_row = (
                await uow.session.execute(
                    text("SELECT family_id FROM public.auth_sessions WHERE id = :sid"),
                    {"sid": current_session_id},
                )
            ).mappings().one()
            keep_family_id = UUID(str(sess_row["family_id"]))

            changed = (
                await uow.session.execute(
                    text("SELECT public.app_change_local_password(:uid, :ph)"),
                    {"uid": user_id, "ph": hash_password(new_password)},
                )
            ).scalar_one()
            if not changed:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Active local identity not found",
                )

            await uow.session.execute(
                text("SELECT public.app_revoke_other_families(:uid, :fid)"),
                {"uid": user_id, "fid": keep_family_id},
            )
            await _record_security_event(
                uow.session,
                tenant_id=None,
                project_id=None,
                actor_id=user_id,
                action="auth.password_changed",
                resource_type="user",
                resource_id=user_id,
                result="succeeded",
                request_id=request_id,
            )

    async def platform_create_user(
        self,
        *,
        actor_id: UUID,
        body: PlatformCreateUserRequest,
        request_id: str,
    ) -> UserSummary:
        """Create a global user and local credential (platform_admin only)."""
        email_norm = normalize_email(body.email)
        pw_hash = hash_password(body.password)
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=actor_id,
            is_platform_admin=True,
        ) as uow:
            try:
                async with uow.session.begin_nested():
                    row = (
                        await uow.session.execute(
                            text(
                                "SELECT * FROM public.app_platform_create_user(:email, :uname, :ph)"
                            ),
                            {
                                "email": email_norm,
                                "uname": body.username.strip(),
                                "ph": pw_hash,
                            },
                        )
                    ).mappings().one()
            except IntegrityError as exc:
                raise AppError(
                    status_code=409,
                    code="RESOURCE_CONFLICT",
                    message="A user with this email already exists",
                ) from exc

            new_uid = UUID(str(row["id"]))
            await _record_security_event(
                uow.session,
                tenant_id=None,
                project_id=None,
                actor_id=actor_id,
                action="platform.user_created",
                resource_type="user",
                resource_id=new_uid,
                result="succeeded",
                request_id=request_id,
            )

        return UserSummary(
            id=new_uid,
            email=str(row["email_norm"]),
            username=str(row["username"]),
            status=str(row["status"]),
            revision=int(row["revision"]),
            created_at=row["created_at"],
        )

    async def platform_update_user_status(
        self,
        *,
        actor_id: UUID,
        target_user_id: UUID,
        expected_revision: int,
        body: PlatformUpdateUserRequest,
        request_id: str,
    ) -> UserSummary:
        """Enable or disable a global user with ETag revision lock (platform_admin only)."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=actor_id,
            is_platform_admin=True,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        "SELECT * FROM public.app_platform_update_user_status(:uid, :st, :rev)"
                    ),
                    {
                        "uid": target_user_id,
                        "st": body.status,
                        "rev": expected_revision,
                    },
                )
            ).mappings().one()

            outcome = str(row["outcome"])
            if outcome == "not_found":
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="User not found",
                )
            if outcome == "mismatch":
                raise AppError(
                    status_code=412,
                    code="REVISION_MISMATCH",
                    message="User revision does not match If-Match header",
                )

            await _record_security_event(
                uow.session,
                tenant_id=None,
                project_id=None,
                actor_id=actor_id,
                action="platform.user_status_updated",
                resource_type="user",
                resource_id=target_user_id,
                result="succeeded",
                request_id=request_id,
                metadata={"status": body.status},
            )
            if body.status == "disabled":
                await record_ledger_in_session(
                    uow.session,
                    tenant_id=None,
                    project_id=None,
                    event_type="user_disabled",
                    target_id=target_user_id,
                    actor_id=actor_id,
                    summary={"status": body.status},
                    dr_ledger_path=self._settings.dr_ledger_path,
                )

        return UserSummary(
            id=UUID(str(row["id"])),
            email=str(row["email_norm"]),
            username=str(row["username"]),
            status=str(row["status"]),
            revision=int(row["revision"]),
            created_at=row["created_at"],
        )
