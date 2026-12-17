"""Async database engine, ScopedUnitOfWork, and readiness probes."""

from __future__ import annotations

from types import TracebackType
from uuid import UUID
from weakref import WeakKeyDictionary

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

_SESSION_FACTORIES: WeakKeyDictionary[AsyncEngine, async_sessionmaker[AsyncSession]] = (
    WeakKeyDictionary()
)


def create_engine(database_url: str) -> AsyncEngine:
    """Create configured SQLAlchemy async engine."""
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=20,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create or reuse a cached async session factory per engine."""
    factory = _SESSION_FACTORIES.get(engine)
    if factory is None:
        factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        _SESSION_FACTORIES[engine] = factory
    return factory


class ScopedUnitOfWork:
    """Explicit transaction context binding transaction-local PostgreSQL RLS settings."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        user_id: UUID | None = None,
        tenant_id: UUID | None = None,
        project_id: UUID | None = None,
        is_platform_admin: bool = False,
        audit_scope: str = "",
        tenant_audit_allowed: bool = False,
        project_audit_allowed: bool = False,
        cascade_tenant_revoke: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._user_id = str(user_id) if user_id is not None else ""
        self._tenant_id = str(tenant_id) if tenant_id is not None else ""
        self._project_id = str(project_id) if project_id is not None else ""
        self._is_platform_admin = "true" if is_platform_admin else "false"
        self._audit_scope = audit_scope
        self._tenant_audit_allowed = "true" if tenant_audit_allowed else "false"
        self._project_audit_allowed = "true" if project_audit_allowed else "false"
        self._cascade_tenant_revoke = "true" if cascade_tenant_revoke else "false"
        self._session: AsyncSession | None = None

    @property
    def session(self) -> AsyncSession:
        """Return active transaction session or raise if not entered."""
        if self._session is None:
            raise RuntimeError("ScopedUnitOfWork must be entered via async with")
        return self._session

    async def __aenter__(self) -> ScopedUnitOfWork:
        self._session = self._session_factory()
        await self._session.begin()
        await self._session.execute(
            text(
                "SELECT "
                "set_config('app.user_id', :user_id, true), "
                "set_config('app.tenant_id', :tenant_id, true), "
                "set_config('app.project_id', :project_id, true), "
                "set_config('app.is_platform_admin', :is_platform_admin, true), "
                "set_config('app.audit_scope', :audit_scope, true), "
                "set_config('app.tenant_audit_allowed', :tenant_audit_allowed, true), "
                "set_config('app.project_audit_allowed', :project_audit_allowed, true), "
                "set_config('app.cascade_tenant_revoke', :cascade_tenant_revoke, true)"
            ),
            {
                "user_id": self._user_id,
                "tenant_id": self._tenant_id,
                "project_id": self._project_id,
                "is_platform_admin": self._is_platform_admin,
                "audit_scope": self._audit_scope,
                "tenant_audit_allowed": self._tenant_audit_allowed,
                "project_audit_allowed": self._project_audit_allowed,
                "cascade_tenant_revoke": self._cascade_tenant_revoke,
            },
        )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None:
                await self._session.rollback()
            else:
                await self._session.commit()
        finally:
            await self._session.close()
            self._session = None


async def check_database_ready(engine: AsyncEngine) -> tuple[bool, str]:
    """Verify database connectivity and Alembic migration state."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
            result = await conn.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'alembic_version'"
                    ")"
                )
            )
            has_alembic = bool(result.scalar())
            if not has_alembic:
                return False, "alembic_version table missing"
            version_res = await conn.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            )
            version = version_res.scalar()
            return True, f"revision={version or 'empty'}"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
