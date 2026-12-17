"""Tenant, project, membership management, and real-time authorization verification."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.access.permissions import (
    PERM_PROJECT_MEMBER_MANAGE_ADMIN,
    PERM_TENANT_MEMBER_MANAGE_ADMIN,
    compute_effective_permissions,
)
from app.access.schemas import (
    CreateProjectRequest,
    PlatformCreateTenantRequest,
    ProjectDetail,
    ProjectMemberItem,
    TenantDetail,
    TenantMemberItem,
    UpsertProjectMemberRequest,
    UpsertTenantMemberRequest,
)
from app.access.scope import ProjectScope
from app.core.config import get_settings
from app.core.db import ScopedUnitOfWork
from app.core.errors import AppError
from app.core.idempotency import (
    acquire_idempotency_slot,
    complete_idempotency_slot,
    compute_request_hash,
)
from app.core.schemas import Page
from app.dr.service import record_ledger_in_session
from app.identity.schemas import TenantSummary


@dataclass(frozen=True)
class VerifiedContext:
    """Real-time database-verified identity and authorization context."""

    user_id: UUID
    session_id: UUID
    email: str
    username: str
    is_platform_admin: bool
    tenant_id: UUID | None
    tenant_role: str | None
    project_id: UUID | None
    project_role: str | None
    permissions: frozenset[str]

    def to_project_scope(self) -> ProjectScope:
        """Convert verified project context into immutable ProjectScope."""
        if self.tenant_id is None or self.project_id is None:
            raise RuntimeError("Tenant and project IDs are required for ProjectScope")
        return ProjectScope(
            tenant_id=self.tenant_id,
            project_id=self.project_id,
            user_id=self.user_id,
            permissions=self.permissions,
        )


def _encode_member_cursor(ts: datetime, uid: UUID) -> str:
    return base64.urlsafe_b64encode(
        json.dumps({"ts": ts.isoformat(), "id": str(uid)}).encode()
    ).decode()


def _decode_member_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
        return datetime.fromisoformat(str(data["ts"])), UUID(str(data["id"]))
    except Exception as exc:  # noqa: BLE001
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="Invalid pagination cursor",
        ) from exc


def parse_if_match_revision(if_match: str | None) -> int:
    """Parse strict integer revision from If-Match header."""
    if if_match is None or not if_match.strip():
        raise AppError(
            status_code=428,
            code="PRECONDITION_REQUIRED",
            message="If-Match header is required",
        )
    cleaned = if_match.strip().strip('"')
    if cleaned.startswith("W/"):
        cleaned = cleaned[2:].strip('"')
    try:
        rev = int(cleaned)
    except ValueError as exc:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="If-Match header must contain an integer revision",
        ) from exc
    if rev < 1:
        raise AppError(
            status_code=422,
            code="INVALID_INPUT",
            message="If-Match revision must be >= 1",
        )
    return rev


async def _write_audit(
    session: AsyncSession,
    *,
    tenant_id: UUID | None,
    project_id: UUID | None,
    actor_id: UUID,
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
            ":tid, :pid, :aid, :act, :rtype, :rid_res, :res, :req_id, CAST(:meta AS jsonb)"
            ")"
        ),
        {
            "tid": tenant_id,
            "pid": project_id,
            "aid": actor_id,
            "act": action,
            "rtype": resource_type,
            "rid_res": resource_id,
            "res": result,
            "req_id": request_id,
            "meta": json.dumps(metadata or {}),
        },
    )


class AccessService:
    """Service enforcing real-time tenant/project authorization and membership mutations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def verify_realtime_context(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
        tenant_id: UUID | None = None,
        project_id: UUID | None = None,
    ) -> VerifiedContext:
        """Verify live session, user status, tenant membership, and project membership."""
        async with ScopedUnitOfWork(self._session_factory) as uow:
            row = (
                await uow.session.execute(
                    text(
                        "SELECT * FROM public.app_verify_access_context(:uid, :sid, :tid, :pid)"
                    ),
                    {
                        "uid": user_id,
                        "sid": session_id,
                        "tid": tenant_id,
                        "pid": project_id,
                    },
                )
            ).mappings().first()
            frozen_row = None
            if tenant_id is not None and project_id is not None:
                try:
                    async with uow.session.begin_nested():
                        frozen_row = (
                            await uow.session.execute(
                                text("SELECT * FROM public.app_is_project_frozen(:tid, :pid)"),
                                {"tid": tenant_id, "pid": project_id},
                            )
                        ).mappings().first()
                except DBAPIError as exc:
                    raise AppError(
                        status_code=503,
                        code="SERVICE_UNAVAILABLE",
                        message="Unable to verify project freeze state",
                    ) from exc

        if row is None or not bool(row["session_active"]):
            raise AppError(
                status_code=401,
                code="SESSION_EXPIRED",
                message="Session has expired or been revoked",
            )
        if row["user_status"] != "active":
            raise AppError(
                status_code=403,
                code="ACTION_FORBIDDEN",
                message="User account is disabled",
            )

        active_tenant_role: str | None = None
        if tenant_id is not None:
            if (
                row["tenant_status"] != "active"
                or row["tenant_member_status"] != "active"
                or row["tenant_role"] is None
            ):
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Tenant not found",
                )
            active_tenant_role = str(row["tenant_role"])

        active_project_role: str | None = None
        if project_id is not None:
            if row["project_status"] != "active":
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Project not found",
                )
            has_project_member = (
                row["project_member_status"] == "active" and row["project_role"] is not None
            )
            is_tenant_admin = active_tenant_role in {"tenant_owner", "tenant_admin"}
            if not has_project_member and not is_tenant_admin:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Project not found",
                )
            if has_project_member:
                active_project_role = str(row["project_role"])
            if frozen_row is not None and bool(frozen_row["frozen"]):
                raise AppError(
                    status_code=503,
                    code="PROJECT_FROZEN",
                    message=(
                        "Project is frozen pending DR reconciliation: "
                        f"{frozen_row['freeze_reason']}"
                    ),
                )

        permissions = compute_effective_permissions(
            tenant_role=active_tenant_role,
            project_role=active_project_role,
        )
        return VerifiedContext(
            user_id=user_id,
            session_id=session_id,
            email=str(row["email_norm"]),
            username=str(row["username"]),
            is_platform_admin=bool(row["is_platform_admin"]),
            tenant_id=tenant_id,
            tenant_role=active_tenant_role,
            project_id=project_id,
            project_role=active_project_role,
            permissions=permissions,
        )

    async def platform_create_tenant(
        self,
        *,
        actor_id: UUID,
        idempotency_key: str,
        body: PlatformCreateTenantRequest,
        request_id: str,
    ) -> tuple[TenantDetail, bool]:
        """Create tenant and assign initial tenant_owner atomically (idempotent)."""
        req_hash = compute_request_hash(
            {
                "slug": body.slug,
                "name": body.name.strip(),
                "initial_owner_user_id": str(body.initial_owner_user_id),
            }
        )
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=actor_id,
            is_platform_admin=True,
        ) as uow:
            slot_id, hit = await acquire_idempotency_slot(
                uow.session,
                scope_level="platform",
                tenant_id=None,
                project_id=None,
                actor_id=actor_id,
                operation="platform_create_tenant",
                resource_key="tenants",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if hit is not None:
                row = (
                    await uow.session.execute(
                        text(
                            "SELECT id, slug, name, status, revision, created_at "
                            "FROM public.tenants WHERE id = :tid"
                        ),
                        {"tid": hit.resource_ref_id},
                    )
                ).mappings().one()
                return (
                    TenantDetail(
                        id=UUID(str(row["id"])),
                        slug=str(row["slug"]),
                        name=str(row["name"]),
                        status=str(row["status"]),
                        revision=int(row["revision"]),
                        created_at=row["created_at"],
                    ),
                    True,
                )

            assert slot_id is not None
            owner_row = (
                await uow.session.execute(
                    text("SELECT status FROM public.users WHERE id = :uid"),
                    {"uid": body.initial_owner_user_id},
                )
            ).mappings().first()
            if owner_row is None or owner_row["status"] != "active":
                raise AppError(
                    status_code=422,
                    code="INVALID_INPUT",
                    message="initial_owner_user_id must refer to an active user",
                )

            tenant_id = uuid4()
            try:
                async with uow.session.begin_nested():
                    row = (
                        await uow.session.execute(
                            text(
                                """
                                INSERT INTO public.tenants (id, slug, name, status)
                                VALUES (:id, :slug, :name, 'active')
                                RETURNING id, slug, name, status, revision, created_at
                                """
                            ),
                            {"id": tenant_id, "slug": body.slug, "name": body.name.strip()},
                        )
                    ).mappings().one()
            except IntegrityError as exc:
                raise AppError(
                    status_code=409,
                    code="RESOURCE_CONFLICT",
                    message="Tenant slug already exists",
                ) from exc

            # Insert initial tenant_owner inside same transaction under tenant_id context
            await uow.session.execute(
                text("SELECT set_config('app.tenant_id', :tid, true)"),
                {"tid": str(tenant_id)},
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.tenant_memberships (tenant_id, user_id, role, status)
                    VALUES (:tid, :uid, 'tenant_owner', 'active')
                    """
                ),
                {"tid": tenant_id, "uid": body.initial_owner_user_id},
            )
            await complete_idempotency_slot(
                uow.session,
                record_id=slot_id,
                status_code=201,
                resource_ref_type="tenant",
                resource_ref_id=tenant_id,
            )
            await _write_audit(
                uow.session,
                tenant_id=None,
                project_id=None,
                actor_id=actor_id,
                action="platform.tenant_created",
                resource_type="tenant",
                resource_id=tenant_id,
                result="succeeded",
                request_id=request_id,
                metadata={"slug": body.slug},
            )

        return (
            TenantDetail(
                id=UUID(str(row["id"])),
                slug=str(row["slug"]),
                name=str(row["name"]),
                status=str(row["status"]),
                revision=int(row["revision"]),
                created_at=row["created_at"],
            ),
            False,
        )

    async def list_my_tenants(self, *, user_id: UUID) -> Page[TenantSummary]:
        """List active tenants for the authenticated user."""
        async with ScopedUnitOfWork(self._session_factory, user_id=user_id) as uow:
            rows = (
                await uow.session.execute(
                    text("SELECT * FROM public.app_list_my_tenants(:uid)"),
                    {"uid": user_id},
                )
            ).mappings().all()

        return Page(
            items=[
                TenantSummary(
                    id=UUID(str(r["id"])),
                    slug=str(r["slug"]),
                    name=str(r["name"]),
                    status=str(r["status"]),
                    role=str(r["role"]),
                    revision=int(r["revision"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ],
            next_cursor=None,
        )

    async def list_projects(self, *, user_id: UUID, tenant_id: UUID) -> Page[ProjectDetail]:
        """List authorized projects in the given tenant."""
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=user_id,
            tenant_id=tenant_id,
        ) as uow:
            rows = (
                await uow.session.execute(
                    text("SELECT * FROM public.app_list_my_projects(:uid, :tid)"),
                    {"uid": user_id, "tid": tenant_id},
                )
            ).mappings().all()

        return Page(
            items=[
                ProjectDetail(
                    id=UUID(str(r["id"])),
                    tenant_id=UUID(str(r["tenant_id"])),
                    name=str(r["name"]),
                    description=str(r["description"]) if r["description"] is not None else None,
                    status=str(r["status"]),
                    project_role=str(r["project_role"]) if r["project_role"] is not None else None,
                    revision=int(r["revision"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ],
            next_cursor=None,
        )

    async def create_project(
        self,
        *,
        ctx: VerifiedContext,
        tenant_id: UUID,
        idempotency_key: str,
        body: CreateProjectRequest,
        request_id: str,
    ) -> tuple[ProjectDetail, bool]:
        """Create a project and assign its initial project_admin atomically (idempotent)."""
        req_hash = compute_request_hash(
            {
                "name": body.name.strip(),
                "description": body.description,
                "initial_admin_user_id": str(body.initial_admin_user_id),
            }
        )
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=tenant_id,
        ) as uow:
            slot_id, hit = await acquire_idempotency_slot(
                uow.session,
                scope_level="tenant",
                tenant_id=tenant_id,
                project_id=None,
                actor_id=ctx.user_id,
                operation="create_project",
                resource_key="projects",
                idempotency_key=idempotency_key,
                request_hash=req_hash,
            )
            if hit is not None:
                row = (
                    await uow.session.execute(
                        text(
                            "SELECT id, tenant_id, name, description, status, revision, created_at "
                            "FROM public.projects WHERE id = :pid"
                        ),
                        {"pid": hit.resource_ref_id},
                    )
                ).mappings().one()
                return (
                    ProjectDetail(
                        id=UUID(str(row["id"])),
                        tenant_id=UUID(str(row["tenant_id"])),
                        name=str(row["name"]),
                        description=row["description"],
                        status=str(row["status"]),
                        project_role=None,
                        revision=int(row["revision"]),
                        created_at=row["created_at"],
                    ),
                    True,
                )

            assert slot_id is not None
            tm_row = (
                await uow.session.execute(
                    text(
                        "SELECT status FROM public.tenant_memberships "
                        "WHERE tenant_id = :tid AND user_id = :uid"
                    ),
                    {"tid": tenant_id, "uid": body.initial_admin_user_id},
                )
            ).mappings().first()
            if tm_row is None or tm_row["status"] != "active":
                raise AppError(
                    status_code=422,
                    code="INVALID_INPUT",
                    message="initial_admin_user_id must be an active member of this tenant",
                )

            project_id = uuid4()
            row = (
                await uow.session.execute(
                    text(
                        """
                        INSERT INTO public.projects (id, tenant_id, name, description, status)
                        VALUES (:id, :tid, :name, :desc, 'active')
                        RETURNING id, tenant_id, name, description, status, revision, created_at
                        """
                    ),
                    {
                        "id": project_id,
                        "tid": tenant_id,
                        "name": body.name.strip(),
                        "desc": body.description,
                    },
                )
            ).mappings().one()

            await uow.session.execute(
                text("SELECT set_config('app.project_id', :pid, true)"),
                {"pid": str(project_id)},
            )
            await uow.session.execute(
                text(
                    """
                    INSERT INTO public.project_memberships (
                        tenant_id, project_id, user_id, role, status
                    ) VALUES (:tid, :pid, :uid, 'project_admin', 'active')
                    """
                ),
                {"tid": tenant_id, "pid": project_id, "uid": body.initial_admin_user_id},
            )
            await complete_idempotency_slot(
                uow.session,
                record_id=slot_id,
                status_code=201,
                resource_ref_type="project",
                resource_ref_id=project_id,
            )
            await _write_audit(
                uow.session,
                tenant_id=tenant_id,
                project_id=None,
                actor_id=ctx.user_id,
                action="tenant.project_created",
                resource_type="project",
                resource_id=project_id,
                result="succeeded",
                request_id=request_id,
                metadata={"name": body.name.strip()},
            )

        return (
            ProjectDetail(
                id=UUID(str(row["id"])),
                tenant_id=UUID(str(row["tenant_id"])),
                name=str(row["name"]),
                description=row["description"],
                status=str(row["status"]),
                project_role=(
                    "project_admin" if body.initial_admin_user_id == ctx.user_id else None
                ),
                revision=int(row["revision"]),
                created_at=row["created_at"],
            ),
            False,
        )

    async def get_project(self, *, ctx: VerifiedContext) -> ProjectDetail:
        """Fetch authorized project metadata."""
        assert ctx.tenant_id is not None and ctx.project_id is not None
        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
            project_id=ctx.project_id,
        ) as uow:
            row = (
                await uow.session.execute(
                    text(
                        "SELECT id, tenant_id, name, description, status, revision, created_at "
                        "FROM public.projects WHERE id = :pid"
                    ),
                    {"pid": ctx.project_id},
                )
            ).mappings().first()
        if row is None:
            raise AppError(status_code=404, code="RESOURCE_NOT_FOUND", message="Project not found")
        return ProjectDetail(
            id=UUID(str(row["id"])),
            tenant_id=UUID(str(row["tenant_id"])),
            name=str(row["name"]),
            description=row["description"],
            status=str(row["status"]),
            project_role=ctx.project_role,
            revision=int(row["revision"]),
            created_at=row["created_at"],
        )

    async def list_tenant_members(
        self,
        *,
        ctx: VerifiedContext,
        cursor: str | None,
        page_size: int,
    ) -> Page[TenantMemberItem]:
        """List tenant memberships with stable cursor pagination."""
        assert ctx.tenant_id is not None
        c_ts: datetime | None = None
        c_uid: UUID | None = None
        if cursor is not None:
            c_ts, c_uid = _decode_member_cursor(cursor)

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
        ) as uow:
            if c_ts is None:
                rows = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT tm.user_id, tm.role, tm.status, tm.revision, tm.updated_at,
                                   tm.created_at
                            FROM public.tenant_memberships AS tm
                            WHERE tm.tenant_id = :tid
                            ORDER BY tm.created_at ASC, tm.user_id ASC
                            LIMIT :limit_plus_one
                            """
                        ),
                        {"tid": ctx.tenant_id, "limit_plus_one": page_size + 1},
                    )
                ).mappings().all()
            else:
                rows = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT tm.user_id, tm.role, tm.status, tm.revision, tm.updated_at,
                                   tm.created_at
                            FROM public.tenant_memberships AS tm
                            WHERE tm.tenant_id = :tid
                              AND (tm.created_at, tm.user_id) > (:c_ts, :c_uid)
                            ORDER BY tm.created_at ASC, tm.user_id ASC
                            LIMIT :limit_plus_one
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "c_ts": c_ts,
                            "c_uid": c_uid,
                            "limit_plus_one": page_size + 1,
                        },
                    )
                ).mappings().all()

            user_ids = [UUID(str(r["user_id"])) for r in rows[:page_size]]
            users_map: dict[UUID, tuple[str, str]] = {}
            if user_ids:
                profile_rows = (
                    await uow.session.execute(
                        text(
                            "SELECT * FROM public.app_get_tenant_member_profiles(:tid, :uids)"
                        ),
                        {"tid": ctx.tenant_id, "uids": user_ids},
                    )
                ).mappings().all()
                for pr in profile_rows:
                    users_map[UUID(str(pr["user_id"]))] = (
                        str(pr["email_norm"]),
                        str(pr["username"]),
                    )

        has_more = len(rows) > page_size
        sliced = rows[:page_size]
        items = [
            TenantMemberItem(
                user_id=UUID(str(r["user_id"])),
                email=users_map.get(UUID(str(r["user_id"])), ("hidden", "member"))[0],
                username=users_map.get(UUID(str(r["user_id"])), ("hidden", "member"))[1],
                role=str(r["role"]),
                status=str(r["status"]),
                revision=int(r["revision"]),
                updated_at=r["updated_at"],
            )
            for r in sliced
        ]
        next_cursor = (
            _encode_member_cursor(sliced[-1]["created_at"], items[-1].user_id)
            if has_more and items
            else None
        )
        return Page(items=items, next_cursor=next_cursor)

    async def upsert_tenant_member(
        self,
        *,
        ctx: VerifiedContext,
        target_user_id: UUID,
        body: UpsertTenantMemberRequest,
        if_match: str | None,
        if_none_match: str | None,
        request_id: str,
    ) -> TenantMemberItem:
        """Add or update tenant membership (never alters global users.status)."""
        assert ctx.tenant_id is not None
        if (if_none_match is None or if_none_match.strip() != "*") and (
            if_match is None or not if_match.strip()
        ):
            raise AppError(
                status_code=428,
                code="PRECONDITION_REQUIRED",
                message="If-Match or If-None-Match: * header is required",
            )

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
        ) as uow:
            # Lock tenant row to serialize owner changes and last-owner protection
            await uow.session.execute(
                text("SELECT id FROM public.tenants WHERE id = :tid FOR UPDATE"),
                {"tid": ctx.tenant_id},
            )

            existing = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, role, status, revision, updated_at
                        FROM public.tenant_memberships
                        WHERE tenant_id = :tid AND user_id = :uid
                        FOR UPDATE
                        """
                    ),
                    {"tid": ctx.tenant_id, "uid": target_user_id},
                )
            ).mappings().first()

            can_manage_admin = PERM_TENANT_MEMBER_MANAGE_ADMIN in ctx.permissions

            if if_none_match is not None and if_none_match.strip() == "*":
                if existing is not None:
                    raise AppError(
                        status_code=412,
                        code="REVISION_MISMATCH",
                        message="Tenant membership already exists",
                    )
                if body.role in {"tenant_owner", "tenant_admin"} and not can_manage_admin:
                    raise AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Only tenant_owner can assign owner or admin roles",
                    )
                try:
                    async with uow.session.begin_nested():
                        row = (
                            await uow.session.execute(
                                text(
                                    """
                                    INSERT INTO public.tenant_memberships (
                                        tenant_id, user_id, role, status
                                    ) VALUES (:tid, :uid, :role, :status)
                                    RETURNING user_id, role, status, revision, updated_at
                                    """
                                ),
                                {
                                    "tid": ctx.tenant_id,
                                    "uid": target_user_id,
                                    "role": body.role,
                                    "status": body.status,
                                },
                            )
                        ).mappings().one()
                except IntegrityError as exc:
                    raise AppError(
                        status_code=422,
                        code="INVALID_INPUT",
                        message="Target user does not exist",
                    ) from exc
            else:
                expected_rev = parse_if_match_revision(if_match)
                if existing is None:
                    raise AppError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Tenant membership not found",
                    )
                if int(existing["revision"]) != expected_rev:
                    raise AppError(
                        status_code=412,
                        code="REVISION_MISMATCH",
                        message="Tenant membership revision mismatch",
                    )

                touches_admin_role = (
                    existing["role"] in {"tenant_owner", "tenant_admin"}
                    or body.role in {"tenant_owner", "tenant_admin"}
                )
                if touches_admin_role and not can_manage_admin:
                    raise AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Only tenant_owner can modify owner or admin memberships",
                    )

                demoting_or_disabling_owner = (
                    existing["role"] == "tenant_owner"
                    and existing["status"] == "active"
                    and (body.role != "tenant_owner" or body.status != "active")
                )
                if demoting_or_disabling_owner:
                    other_owners = (
                        await uow.session.execute(
                            text(
                                """
                                SELECT count(*) FROM public.tenant_memberships
                                WHERE tenant_id = :tid
                                  AND role = 'tenant_owner'
                                  AND status = 'active'
                                  AND user_id <> :uid
                                """
                            ),
                            {"tid": ctx.tenant_id, "uid": target_user_id},
                        )
                    ).scalar_one()
                    if int(other_owners) == 0:
                        raise AppError(
                            status_code=409,
                            code="LAST_OWNER_PROTECTED",
                            message="Cannot demote or disable the last active tenant_owner",
                        )

                row = (
                    await uow.session.execute(
                        text(
                            """
                            UPDATE public.tenant_memberships
                            SET role = :role,
                                status = :status,
                                revision = revision + 1,
                                updated_at = now()
                            WHERE tenant_id = :tid AND user_id = :uid
                            RETURNING user_id, role, status, revision, updated_at
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "uid": target_user_id,
                            "role": body.role,
                            "status": body.status,
                        },
                    )
                ).mappings().one()

                if body.status == "disabled":
                    await uow.session.execute(
                        text("SELECT public.app_revoke_tenant_member_projects(:tid, :uid)"),
                        {"tid": ctx.tenant_id, "uid": target_user_id},
                    )

            await _write_audit(
                uow.session,
                tenant_id=ctx.tenant_id,
                project_id=None,
                actor_id=ctx.user_id,
                action="tenant.member_upserted",
                resource_type="tenant_membership",
                resource_id=target_user_id,
                result="succeeded",
                request_id=request_id,
                metadata={"role": body.role, "status": body.status},
            )

        return TenantMemberItem(
            user_id=UUID(str(row["user_id"])),
            email="",
            username="",
            role=str(row["role"]),
            status=str(row["status"]),
            revision=int(row["revision"]),
            updated_at=row["updated_at"],
        )

    async def delete_tenant_member(
        self,
        *,
        ctx: VerifiedContext,
        target_user_id: UUID,
        if_match: str | None,
        request_id: str,
    ) -> None:
        """Remove tenant membership and cascade revoke project memberships in this tenant."""
        assert ctx.tenant_id is not None
        expected_rev = parse_if_match_revision(if_match)

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
        ) as uow:
            await uow.session.execute(
                text("SELECT id FROM public.tenants WHERE id = :tid FOR UPDATE"),
                {"tid": ctx.tenant_id},
            )
            existing = (
                await uow.session.execute(
                    text(
                        """
                        SELECT role, status, revision
                        FROM public.tenant_memberships
                        WHERE tenant_id = :tid AND user_id = :uid
                        FOR UPDATE
                        """
                    ),
                    {"tid": ctx.tenant_id, "uid": target_user_id},
                )
            ).mappings().first()

            if existing is None:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Tenant membership not found",
                )
            if int(existing["revision"]) != expected_rev:
                raise AppError(
                    status_code=412,
                    code="REVISION_MISMATCH",
                    message="Tenant membership revision mismatch",
                )

            if (
                existing["role"] in {"tenant_owner", "tenant_admin"}
                and PERM_TENANT_MEMBER_MANAGE_ADMIN not in ctx.permissions
            ):
                raise AppError(
                    status_code=403,
                    code="ACTION_FORBIDDEN",
                    message="Only tenant_owner can remove owner or admin memberships",
                )

            if existing["role"] == "tenant_owner" and existing["status"] == "active":
                other_owners = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT count(*) FROM public.tenant_memberships
                            WHERE tenant_id = :tid
                              AND role = 'tenant_owner'
                              AND status = 'active'
                              AND user_id <> :uid
                            """
                        ),
                        {"tid": ctx.tenant_id, "uid": target_user_id},
                    )
                ).scalar_one()
                if int(other_owners) == 0:
                    raise AppError(
                        status_code=409,
                        code="LAST_OWNER_PROTECTED",
                        message="Cannot remove the last active tenant_owner",
                    )

            # Cascade remove project memberships inside this tenant via restricted function
            await uow.session.execute(
                text("SELECT public.app_revoke_tenant_member_projects(:tid, :uid)"),
                {"tid": ctx.tenant_id, "uid": target_user_id},
            )
            await uow.session.execute(
                text(
                    "DELETE FROM public.tenant_memberships "
                    "WHERE tenant_id = :tid AND user_id = :uid"
                ),
                {"tid": ctx.tenant_id, "uid": target_user_id},
            )
            await _write_audit(
                uow.session,
                tenant_id=ctx.tenant_id,
                project_id=None,
                actor_id=ctx.user_id,
                action="tenant.member_removed",
                resource_type="tenant_membership",
                resource_id=target_user_id,
                result="succeeded",
                request_id=request_id,
            )
            await record_ledger_in_session(
                uow.session,
                tenant_id=ctx.tenant_id,
                project_id=None,
                event_type="member_revoked",
                target_id=target_user_id,
                actor_id=ctx.user_id,
                summary={"scope": "tenant", "previous_role": str(existing["role"])},
                dr_ledger_path=get_settings().dr_ledger_path,
            )

    async def list_project_members(
        self,
        *,
        ctx: VerifiedContext,
        cursor: str | None,
        page_size: int,
    ) -> Page[ProjectMemberItem]:
        """List project memberships."""
        assert ctx.tenant_id is not None and ctx.project_id is not None
        c_ts: datetime | None = None
        c_uid: UUID | None = None
        if cursor is not None:
            c_ts, c_uid = _decode_member_cursor(cursor)

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
            project_id=ctx.project_id,
        ) as uow:
            if c_ts is None:
                rows = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT pm.user_id, pm.role, pm.status, pm.revision, pm.updated_at,
                                   pm.created_at
                            FROM public.project_memberships AS pm
                            WHERE pm.tenant_id = :tid AND pm.project_id = :pid
                            ORDER BY pm.created_at ASC, pm.user_id ASC
                            LIMIT :limit_plus_one
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "pid": ctx.project_id,
                            "limit_plus_one": page_size + 1,
                        },
                    )
                ).mappings().all()
            else:
                rows = (
                    await uow.session.execute(
                        text(
                            """
                            SELECT pm.user_id, pm.role, pm.status, pm.revision, pm.updated_at,
                                   pm.created_at
                            FROM public.project_memberships AS pm
                            WHERE pm.tenant_id = :tid AND pm.project_id = :pid
                              AND (pm.created_at, pm.user_id) > (:c_ts, :c_uid)
                            ORDER BY pm.created_at ASC, pm.user_id ASC
                            LIMIT :limit_plus_one
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "pid": ctx.project_id,
                            "c_ts": c_ts,
                            "c_uid": c_uid,
                            "limit_plus_one": page_size + 1,
                        },
                    )
                ).mappings().all()

            user_ids = [UUID(str(r["user_id"])) for r in rows[:page_size]]
            users_map: dict[UUID, tuple[str, str]] = {}
            if user_ids:
                profile_rows = (
                    await uow.session.execute(
                        text(
                            "SELECT * FROM public.app_get_tenant_member_profiles(:tid, :uids)"
                        ),
                        {"tid": ctx.tenant_id, "uids": user_ids},
                    )
                ).mappings().all()
                for pr in profile_rows:
                    users_map[UUID(str(pr["user_id"]))] = (
                        str(pr["email_norm"]),
                        str(pr["username"]),
                    )

        has_more = len(rows) > page_size
        sliced = rows[:page_size]
        items = [
            ProjectMemberItem(
                user_id=UUID(str(r["user_id"])),
                email=users_map.get(UUID(str(r["user_id"])), ("", ""))[0],
                username=users_map.get(UUID(str(r["user_id"])), ("", ""))[1],
                role=str(r["role"]),
                status=str(r["status"]),
                revision=int(r["revision"]),
                updated_at=r["updated_at"],
            )
            for r in sliced
        ]
        next_cursor = (
            _encode_member_cursor(sliced[-1]["created_at"], items[-1].user_id)
            if has_more and items
            else None
        )
        return Page(items=items, next_cursor=next_cursor)

    async def upsert_project_member(
        self,
        *,
        ctx: VerifiedContext,
        target_user_id: UUID,
        body: UpsertProjectMemberRequest,
        if_match: str | None,
        if_none_match: str | None,
        request_id: str,
    ) -> ProjectMemberItem:
        """Assign or update project membership for an active tenant member."""
        assert ctx.tenant_id is not None and ctx.project_id is not None
        if (if_none_match is None or if_none_match.strip() != "*") and (
            if_match is None or not if_match.strip()
        ):
            raise AppError(
                status_code=428,
                code="PRECONDITION_REQUIRED",
                message="If-Match or If-None-Match: * header is required",
            )

        can_manage_admin = PERM_PROJECT_MEMBER_MANAGE_ADMIN in ctx.permissions

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
            project_id=ctx.project_id,
        ) as uow:
            tm = (
                await uow.session.execute(
                    text(
                        "SELECT status FROM public.tenant_memberships "
                        "WHERE tenant_id = :tid AND user_id = :uid"
                    ),
                    {"tid": ctx.tenant_id, "uid": target_user_id},
                )
            ).mappings().first()
            if tm is None or tm["status"] != "active":
                raise AppError(
                    status_code=422,
                    code="INVALID_INPUT",
                    message="Target user must be an active member of this tenant",
                )

            existing = (
                await uow.session.execute(
                    text(
                        """
                        SELECT id, role, status, revision, updated_at
                        FROM public.project_memberships
                        WHERE tenant_id = :tid AND project_id = :pid AND user_id = :uid
                        FOR UPDATE
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.project_id, "uid": target_user_id},
                )
            ).mappings().first()

            if if_none_match is not None and if_none_match.strip() == "*":
                if existing is not None:
                    raise AppError(
                        status_code=412,
                        code="REVISION_MISMATCH",
                        message="Project membership already exists",
                    )
                if body.role == "project_admin" and not can_manage_admin:
                    raise AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Only tenant_owner or tenant_admin can assign project_admin",
                    )
                row = (
                    await uow.session.execute(
                        text(
                            """
                            INSERT INTO public.project_memberships (
                                tenant_id, project_id, user_id, role, status
                            ) VALUES (:tid, :pid, :uid, :role, :status)
                            RETURNING user_id, role, status, revision, updated_at
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "pid": ctx.project_id,
                            "uid": target_user_id,
                            "role": body.role,
                            "status": body.status,
                        },
                    )
                ).mappings().one()
            else:
                expected_rev = parse_if_match_revision(if_match)
                if existing is None:
                    raise AppError(
                        status_code=404,
                        code="RESOURCE_NOT_FOUND",
                        message="Project membership not found",
                    )
                if int(existing["revision"]) != expected_rev:
                    raise AppError(
                        status_code=412,
                        code="REVISION_MISMATCH",
                        message="Project membership revision mismatch",
                    )
                touches_admin = existing["role"] == "project_admin" or body.role == "project_admin"
                if touches_admin and not can_manage_admin:
                    raise AppError(
                        status_code=403,
                        code="ACTION_FORBIDDEN",
                        message="Only tenant_owner or tenant_admin can modify project_admin",
                    )
                row = (
                    await uow.session.execute(
                        text(
                            """
                            UPDATE public.project_memberships
                            SET role = :role,
                                status = :status,
                                revision = revision + 1,
                                updated_at = now()
                            WHERE tenant_id = :tid AND project_id = :pid AND user_id = :uid
                            RETURNING user_id, role, status, revision, updated_at
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "pid": ctx.project_id,
                            "uid": target_user_id,
                            "role": body.role,
                            "status": body.status,
                        },
                    )
                ).mappings().one()

            await _write_audit(
                uow.session,
                tenant_id=ctx.tenant_id,
                project_id=ctx.project_id,
                actor_id=ctx.user_id,
                action="project.member_upserted",
                resource_type="project_membership",
                resource_id=target_user_id,
                result="succeeded",
                request_id=request_id,
                metadata={"role": body.role, "status": body.status},
            )

        return ProjectMemberItem(
            user_id=UUID(str(row["user_id"])),
            email="",
            username="",
            role=str(row["role"]),
            status=str(row["status"]),
            revision=int(row["revision"]),
            updated_at=row["updated_at"],
        )

    async def delete_project_member(
        self,
        *,
        ctx: VerifiedContext,
        target_user_id: UUID,
        if_match: str | None,
        request_id: str,
    ) -> None:
        """Remove a project membership (immediate revocation on next request)."""
        assert ctx.tenant_id is not None and ctx.project_id is not None
        expected_rev = parse_if_match_revision(if_match)

        async with ScopedUnitOfWork(
            self._session_factory,
            user_id=ctx.user_id,
            tenant_id=ctx.tenant_id,
            project_id=ctx.project_id,
        ) as uow:
            existing = (
                await uow.session.execute(
                    text(
                        """
                        SELECT role, revision
                        FROM public.project_memberships
                        WHERE tenant_id = :tid AND project_id = :pid AND user_id = :uid
                        FOR UPDATE
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.project_id, "uid": target_user_id},
                )
            ).mappings().first()
            if existing is None:
                raise AppError(
                    status_code=404,
                    code="RESOURCE_NOT_FOUND",
                    message="Project membership not found",
                )
            if int(existing["revision"]) != expected_rev:
                raise AppError(
                    status_code=412,
                    code="REVISION_MISMATCH",
                    message="Project membership revision mismatch",
                )
            if (
                existing["role"] == "project_admin"
                and PERM_PROJECT_MEMBER_MANAGE_ADMIN not in ctx.permissions
            ):
                raise AppError(
                    status_code=403,
                    code="ACTION_FORBIDDEN",
                    message="Only tenant_owner or tenant_admin can remove project_admin",
                )

            await uow.session.execute(
                text(
                    """
                    DELETE FROM public.project_memberships
                    WHERE tenant_id = :tid AND project_id = :pid AND user_id = :uid
                    """
                ),
                {"tid": ctx.tenant_id, "pid": ctx.project_id, "uid": target_user_id},
            )
            await _write_audit(
                uow.session,
                tenant_id=ctx.tenant_id,
                project_id=ctx.project_id,
                actor_id=ctx.user_id,
                action="project.member_removed",
                resource_type="project_membership",
                resource_id=target_user_id,
                result="succeeded",
                request_id=request_id,
            )
            await record_ledger_in_session(
                uow.session,
                tenant_id=ctx.tenant_id,
                project_id=ctx.project_id,
                event_type="member_revoked",
                target_id=target_user_id,
                actor_id=ctx.user_id,
                summary={"scope": "project", "previous_role": str(existing["role"])},
                dr_ledger_path=get_settings().dr_ledger_path,
            )
