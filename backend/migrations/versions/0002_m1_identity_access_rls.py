"""M1 identity, tenants, projects, memberships, idempotency, audit, and forced RLS.

Revision ID: 0002_m1_identity_access_rls
Revises: 0001_m0_init_extensions
Create Date: 2026-12-06
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_m1_identity_access_rls"
down_revision: str | Sequence[str] | None = "0001_m0_init_extensions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _exec_all(statements: Sequence[str]) -> None:
    """Execute SQL statements individually (required by asyncpg prepared statements)."""
    for stmt in statements:
        op.execute(stmt)


UPGRADE_STATEMENTS: tuple[str, ...] = (
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'automind_definer') THEN
            CREATE ROLE automind_definer
                NOLOGIN
                NOSUPERUSER
                NOCREATEDB
                NOCREATEROLE
                NOREPLICATION
                NOBYPASSRLS;
        END IF;
    END
    $$;
    """,
    "GRANT USAGE ON SCHEMA public TO automind_definer;",
    # 1. Core tables
    """
    CREATE TABLE public.users (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        email_norm varchar(255) NOT NULL UNIQUE,
        username varchar(64) NOT NULL,
        status varchar(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'disabled')),
        failed_login_count integer NOT NULL DEFAULT 0 CHECK (failed_login_count >= 0),
        locked_until timestamptz NULL,
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now()
    );
    """,
    """
    CREATE TABLE public.user_identities (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        provider varchar(32) NOT NULL CHECK (provider IN ('local', 'oidc', 'wecom', 'dingtalk', 'feishu')),
        issuer varchar(255) NOT NULL,
        subject varchar(255) NOT NULL,
        password_hash text NULL,
        status varchar(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'disabled')),
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (provider, issuer, subject),
        CONSTRAINT ck_local_identity_password CHECK (
            provider <> 'local' OR password_hash IS NOT NULL
        )
    );
    """,
    "CREATE INDEX idx_user_identities_user_id ON public.user_identities (user_id);",
    """
    CREATE TABLE public.auth_sessions (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        family_id uuid NOT NULL,
        token_hash varchar(64) NOT NULL UNIQUE,
        csrf_token_hash varchar(64) NOT NULL,
        expires_at timestamptz NOT NULL,
        rotated_at timestamptz NULL,
        revoked_at timestamptz NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    """,
    "CREATE INDEX idx_auth_sessions_user_family ON public.auth_sessions (user_id, family_id);",
    "CREATE INDEX idx_auth_sessions_expires_revoked ON public.auth_sessions (expires_at, revoked_at);",
    """
    CREATE TABLE public.platform_roles (
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        role varchar(32) NOT NULL CHECK (role IN ('platform_admin')),
        granted_by uuid NULL REFERENCES public.users(id),
        granted_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (user_id, role)
    );
    """,
    """
    CREATE TABLE public.tenants (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        slug varchar(64) NOT NULL UNIQUE,
        name varchar(128) NOT NULL,
        status varchar(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'disabled')),
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_at timestamptz NOT NULL DEFAULT now()
    );
    """,
    """
    CREATE TABLE public.tenant_memberships (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        role varchar(32) NOT NULL CHECK (role IN ('tenant_owner', 'tenant_admin', 'tenant_member')),
        status varchar(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'disabled')),
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, user_id)
    );
    """,
    "CREATE INDEX idx_tenant_memberships_user ON public.tenant_memberships (user_id, status);",
    """
    CREATE TABLE public.projects (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        name varchar(128) NOT NULL,
        description text NULL,
        status varchar(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'archived')),
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, id)
    );
    """,
    "CREATE INDEX idx_projects_tenant_created ON public.projects (tenant_id, created_at, id);",
    """
    CREATE TABLE public.project_memberships (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        user_id uuid NOT NULL,
        role varchar(32) NOT NULL CHECK (role IN ('project_admin', 'analyst', 'operator', 'auditor')),
        status varchar(20) NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'disabled')),
        revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, project_id, user_id),
        CONSTRAINT fk_pm_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE CASCADE,
        CONSTRAINT fk_pm_tenant_member FOREIGN KEY (tenant_id, user_id)
            REFERENCES public.tenant_memberships(tenant_id, user_id) ON DELETE CASCADE
    );
    """,
    "CREATE INDEX idx_project_memberships_user ON public.project_memberships (user_id, status);",
    """
    CREATE TABLE public.idempotency_records (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        scope_level varchar(16) NOT NULL CHECK (scope_level IN ('platform', 'tenant', 'project')),
        tenant_id uuid NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        project_id uuid NULL,
        actor_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
        operation varchar(64) NOT NULL,
        resource_key varchar(128) NOT NULL,
        idempotency_key varchar(128) NOT NULL,
        request_hash varchar(64) NOT NULL,
        state varchar(20) NOT NULL CHECK (state IN ('processing', 'completed')),
        status_code integer NULL,
        resource_ref_type varchar(64) NULL,
        resource_ref_id uuid NULL,
        expires_at timestamptz NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT ck_idem_scope_nulls CHECK (
            (scope_level = 'platform' AND tenant_id IS NULL AND project_id IS NULL)
            OR (scope_level = 'tenant' AND tenant_id IS NOT NULL AND project_id IS NULL)
            OR (scope_level = 'project' AND tenant_id IS NOT NULL AND project_id IS NOT NULL)
        ),
        CONSTRAINT fk_idem_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE CASCADE
    );
    """,
    """
    CREATE UNIQUE INDEX uq_idem_platform
        ON public.idempotency_records (actor_id, operation, resource_key, idempotency_key)
        WHERE scope_level = 'platform';
    """,
    """
    CREATE UNIQUE INDEX uq_idem_tenant
        ON public.idempotency_records (tenant_id, actor_id, operation, resource_key, idempotency_key)
        WHERE scope_level = 'tenant';
    """,
    """
    CREATE UNIQUE INDEX uq_idem_project
        ON public.idempotency_records (
            tenant_id, project_id, actor_id, operation, resource_key, idempotency_key
        )
        WHERE scope_level = 'project';
    """,
    "CREATE INDEX idx_idem_expires ON public.idempotency_records (expires_at);",
    """
    CREATE TABLE public.audit_events (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id uuid NULL REFERENCES public.tenants(id) ON DELETE CASCADE,
        project_id uuid NULL,
        actor_id uuid NULL REFERENCES public.users(id) ON DELETE SET NULL,
        action varchar(128) NOT NULL,
        resource_type varchar(64) NOT NULL,
        resource_id uuid NULL,
        result varchar(20) NOT NULL CHECK (result IN ('succeeded', 'denied', 'failed')),
        request_id varchar(64) NOT NULL,
        metadata_json jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT fk_audit_project FOREIGN KEY (tenant_id, project_id)
            REFERENCES public.projects(tenant_id, id) ON DELETE CASCADE
    );
    """,
    """
    CREATE INDEX idx_audit_tenant_branch
        ON public.audit_events (tenant_id, created_at DESC, id DESC)
        WHERE project_id IS NULL;
    """,
    """
    CREATE INDEX idx_audit_project_branch
        ON public.audit_events (tenant_id, project_id, created_at DESC, id DESC)
        WHERE project_id IS NOT NULL;
    """,
    # 2. Role privileges (append-only audit_events)
    """
    GRANT SELECT, INSERT, UPDATE, DELETE ON
        public.tenants,
        public.tenant_memberships,
        public.projects,
        public.project_memberships,
        public.idempotency_records
        TO automind_api;
    """,
    """
    GRANT SELECT ON
        public.users,
        public.user_identities,
        public.auth_sessions,
        public.platform_roles
        TO automind_api;
    """,
    "REVOKE UPDATE, DELETE ON public.audit_events FROM automind_api, automind_worker;",
    "GRANT SELECT, INSERT ON public.audit_events TO automind_api;",
    "GRANT INSERT ON public.audit_events TO automind_worker;",
    """
    GRANT SELECT, INSERT, UPDATE, DELETE ON
        public.users,
        public.user_identities,
        public.auth_sessions,
        public.platform_roles,
        public.tenants,
        public.tenant_memberships,
        public.projects,
        public.project_memberships,
        public.idempotency_records
        TO automind_definer;
    """,
    "GRANT SELECT, INSERT ON public.audit_events TO automind_definer;",
    # 3. Enable & FORCE RLS on all 10 tables
    "ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.users FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.user_identities ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.user_identities FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.auth_sessions ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.auth_sessions FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.platform_roles ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.platform_roles FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenants ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenants FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenant_memberships ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.tenant_memberships FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.projects ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.projects FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.project_memberships ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.project_memberships FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.idempotency_records ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.idempotency_records FORCE ROW LEVEL SECURITY;",
    "ALTER TABLE public.audit_events ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE public.audit_events FORCE ROW LEVEL SECURITY;",
    # Policies for automind_definer under FORCE RLS
    "CREATE POLICY p_definer_users ON public.users FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_identities ON public.user_identities FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_sessions ON public.auth_sessions FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_platform_roles ON public.platform_roles FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_tenants ON public.tenants FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_tm ON public.tenant_memberships FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_projects ON public.projects FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_pm ON public.project_memberships FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_idem ON public.idempotency_records FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    "CREATE POLICY p_definer_audit ON public.audit_events FOR ALL TO automind_definer USING (true) WITH CHECK (true);",
    # Policies for automind_api
    """
    CREATE POLICY p_api_users_read ON public.users
        FOR SELECT TO automind_api
        USING (
            current_setting('app.is_platform_admin', true) = 'true'
            OR id = NULLIF(current_setting('app.user_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_identities_self ON public.user_identities
        FOR SELECT TO automind_api
        USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
    """,
    """
    CREATE POLICY p_api_sessions_self ON public.auth_sessions
        FOR SELECT TO automind_api
        USING (user_id = NULLIF(current_setting('app.user_id', true), '')::uuid);
    """,
    """
    CREATE POLICY p_api_platform_roles_self ON public.platform_roles
        FOR SELECT TO automind_api
        USING (
            current_setting('app.is_platform_admin', true) = 'true'
            OR user_id = NULLIF(current_setting('app.user_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_tenants_scope ON public.tenants
        FOR ALL TO automind_api
        USING (
            current_setting('app.is_platform_admin', true) = 'true'
            OR id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        )
        WITH CHECK (
            current_setting('app.is_platform_admin', true) = 'true'
        );
    """,
    """
    CREATE POLICY p_api_tm_scope ON public.tenant_memberships
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_projects_scope ON public.projects
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_pm_scope ON public.project_memberships
        FOR ALL TO automind_api
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_idempotency_actor_scope ON public.idempotency_records
        FOR ALL TO automind_api
        USING (
            actor_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            AND (
                (
                    scope_level = 'platform'
                    AND current_setting('app.is_platform_admin', true) = 'true'
                    AND tenant_id IS NULL
                    AND project_id IS NULL
                )
                OR (
                    scope_level = 'tenant'
                    AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                    AND project_id IS NULL
                )
                OR (
                    scope_level = 'project'
                    AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                    AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
                )
            )
        )
        WITH CHECK (
            actor_id = NULLIF(current_setting('app.user_id', true), '')::uuid
            AND (
                (
                    scope_level = 'platform'
                    AND current_setting('app.is_platform_admin', true) = 'true'
                    AND tenant_id IS NULL
                    AND project_id IS NULL
                )
                OR (
                    scope_level = 'tenant'
                    AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                    AND project_id IS NULL
                )
                OR (
                    scope_level = 'project'
                    AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                    AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
                )
            )
        );
    """,
    """
    CREATE POLICY p_api_audit_tenant_read ON public.audit_events
        FOR SELECT TO automind_api
        USING (
            current_setting('app.audit_scope', true) = 'tenant'
            AND current_setting('app.tenant_audit_allowed', true) = 'true'
            AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id IS NULL
        );
    """,
    """
    CREATE POLICY p_api_audit_project_read ON public.audit_events
        FOR SELECT TO automind_api
        USING (
            current_setting('app.audit_scope', true) = 'project'
            AND current_setting('app.project_audit_allowed', true) = 'true'
            AND tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
        );
    """,
    """
    CREATE POLICY p_api_audit_insert ON public.audit_events
        FOR INSERT TO automind_api
        WITH CHECK (
            (
                current_setting('app.is_platform_admin', true) = 'true'
                AND tenant_id IS NULL
                AND project_id IS NULL
            )
            OR (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                AND (
                    project_id IS NULL
                    OR project_id = NULLIF(current_setting('app.project_id', true), '')::uuid
                )
            )
        );
    """,
    # 4. Restricted SECURITY DEFINER functions
    """
    CREATE FUNCTION public.app_lookup_identity_for_login(
        p_provider varchar,
        p_issuer varchar,
        p_subject varchar
    )
    RETURNS TABLE (
        user_id uuid,
        email_norm varchar,
        username varchar,
        user_status varchar,
        failed_login_count integer,
        locked_until timestamptz,
        identity_id uuid,
        identity_status varchar,
        password_hash text
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        SELECT
            u.id,
            u.email_norm,
            u.username,
            u.status,
            u.failed_login_count,
            u.locked_until,
            ui.id,
            ui.status,
            ui.password_hash
        FROM public.user_identities AS ui
        JOIN public.users AS u ON u.id = ui.user_id
        WHERE ui.provider = p_provider
          AND ui.issuer = p_issuer
          AND ui.subject = p_subject
        LIMIT 1;
    $$;
    """,
    "ALTER FUNCTION public.app_lookup_identity_for_login(varchar, varchar, varchar) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_lookup_identity_for_login(varchar, varchar, varchar) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_lookup_identity_for_login(varchar, varchar, varchar) TO automind_api;",
    """
    CREATE FUNCTION public.app_record_login_attempt(
        p_user_id uuid,
        p_success boolean,
        p_lock_threshold integer,
        p_lock_seconds integer
    )
    RETURNS TABLE (
        failed_login_count integer,
        locked_until timestamptz
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    BEGIN
        IF p_success THEN
            RETURN QUERY
            UPDATE public.users AS u
            SET failed_login_count = 0,
                locked_until = NULL,
                updated_at = now()
            WHERE u.id = p_user_id
            RETURNING u.failed_login_count, u.locked_until;
        ELSE
            RETURN QUERY
            UPDATE public.users AS u
            SET failed_login_count = u.failed_login_count + 1,
                locked_until = CASE
                    WHEN u.failed_login_count + 1 >= p_lock_threshold
                        THEN now() + make_interval(secs => p_lock_seconds)
                    ELSE u.locked_until
                END,
                updated_at = now()
            WHERE u.id = p_user_id
            RETURNING u.failed_login_count, u.locked_until;
        END IF;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_record_login_attempt(uuid, boolean, integer, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_record_login_attempt(uuid, boolean, integer, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_record_login_attempt(uuid, boolean, integer, integer) TO automind_api;",
    """
    CREATE FUNCTION public.app_create_auth_session(
        p_user_id uuid,
        p_family_id uuid,
        p_token_hash varchar,
        p_csrf_token_hash varchar,
        p_expires_at timestamptz
    )
    RETURNS uuid
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        INSERT INTO public.auth_sessions (user_id, family_id, token_hash, csrf_token_hash, expires_at)
        VALUES (p_user_id, p_family_id, p_token_hash, p_csrf_token_hash, p_expires_at)
        RETURNING id;
    $$;
    """,
    "ALTER FUNCTION public.app_create_auth_session(uuid, uuid, varchar, varchar, timestamptz) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_create_auth_session(uuid, uuid, varchar, varchar, timestamptz) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_create_auth_session(uuid, uuid, varchar, varchar, timestamptz) TO automind_api;",
    """
    CREATE FUNCTION public.app_lookup_refresh_session(p_token_hash varchar)
    RETURNS TABLE (
        session_id uuid,
        user_id uuid,
        family_id uuid,
        csrf_token_hash varchar,
        expires_at timestamptz,
        rotated_at timestamptz,
        revoked_at timestamptz,
        user_status varchar
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        SELECT
            s.id,
            s.user_id,
            s.family_id,
            s.csrf_token_hash,
            s.expires_at,
            s.rotated_at,
            s.revoked_at,
            u.status
        FROM public.auth_sessions AS s
        JOIN public.users AS u ON u.id = s.user_id
        WHERE s.token_hash = p_token_hash
        LIMIT 1;
    $$;
    """,
    "ALTER FUNCTION public.app_lookup_refresh_session(varchar) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_lookup_refresh_session(varchar) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_lookup_refresh_session(varchar) TO automind_api;",
    """
    CREATE FUNCTION public.app_rotate_auth_session(
        p_old_session_id uuid,
        p_new_token_hash varchar,
        p_new_csrf_token_hash varchar,
        p_new_expires_at timestamptz
    )
    RETURNS uuid
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_user_id uuid;
        v_family_id uuid;
        v_new_id uuid;
    BEGIN
        UPDATE public.auth_sessions
        SET rotated_at = now()
        WHERE id = p_old_session_id
          AND rotated_at IS NULL
          AND revoked_at IS NULL
          AND expires_at > now()
        RETURNING user_id, family_id INTO v_user_id, v_family_id;

        IF v_user_id IS NULL THEN
            RETURN NULL;
        END IF;

        INSERT INTO public.auth_sessions (user_id, family_id, token_hash, csrf_token_hash, expires_at)
        VALUES (v_user_id, v_family_id, p_new_token_hash, p_new_csrf_token_hash, p_new_expires_at)
        RETURNING id INTO v_new_id;

        RETURN v_new_id;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_rotate_auth_session(uuid, varchar, varchar, timestamptz) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_rotate_auth_session(uuid, varchar, varchar, timestamptz) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_rotate_auth_session(uuid, varchar, varchar, timestamptz) TO automind_api;",
    """
    CREATE FUNCTION public.app_revoke_session_family(p_family_id uuid)
    RETURNS integer
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_count integer;
    BEGIN
        UPDATE public.auth_sessions
        SET revoked_at = COALESCE(revoked_at, now())
        WHERE family_id = p_family_id
          AND revoked_at IS NULL;
        GET DIAGNOSTICS v_count = ROW_COUNT;
        RETURN v_count;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_revoke_session_family(uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_revoke_session_family(uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_revoke_session_family(uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_revoke_other_families(p_user_id uuid, p_keep_family_id uuid)
    RETURNS integer
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_count integer;
    BEGIN
        UPDATE public.auth_sessions
        SET revoked_at = now()
        WHERE user_id = p_user_id
          AND family_id <> p_keep_family_id
          AND revoked_at IS NULL;
        GET DIAGNOSTICS v_count = ROW_COUNT;
        RETURN v_count;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_revoke_other_families(uuid, uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_revoke_other_families(uuid, uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_revoke_other_families(uuid, uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_revoke_all_user_sessions(p_user_id uuid)
    RETURNS integer
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_count integer;
    BEGIN
        UPDATE public.auth_sessions
        SET revoked_at = now()
        WHERE user_id = p_user_id
          AND revoked_at IS NULL;
        GET DIAGNOSTICS v_count = ROW_COUNT;
        RETURN v_count;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_revoke_all_user_sessions(uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_revoke_all_user_sessions(uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_revoke_all_user_sessions(uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_verify_access_context(
        p_user_id uuid,
        p_session_id uuid,
        p_tenant_id uuid,
        p_project_id uuid
    )
    RETURNS TABLE (
        session_active boolean,
        user_status varchar,
        email_norm varchar,
        username varchar,
        is_platform_admin boolean,
        tenant_status varchar,
        tenant_role varchar,
        tenant_member_status varchar,
        project_status varchar,
        project_role varchar,
        project_member_status varchar
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        SELECT
            EXISTS (
                SELECT 1 FROM public.auth_sessions AS s
                WHERE s.id = p_session_id
                  AND s.user_id = p_user_id
                  AND s.revoked_at IS NULL
                  AND s.expires_at > now()
            ) AS session_active,
            u.status AS user_status,
            u.email_norm,
            u.username,
            EXISTS (
                SELECT 1 FROM public.platform_roles AS pr
                WHERE pr.user_id = u.id AND pr.role = 'platform_admin'
            ) AS is_platform_admin,
            t.status AS tenant_status,
            tm.role AS tenant_role,
            tm.status AS tenant_member_status,
            p.status AS project_status,
            pm.role AS project_role,
            pm.status AS project_member_status
        FROM public.users AS u
        LEFT JOIN public.tenants AS t ON t.id = p_tenant_id
        LEFT JOIN public.tenant_memberships AS tm
            ON tm.tenant_id = p_tenant_id AND tm.user_id = u.id
        LEFT JOIN public.projects AS p
            ON p.id = p_project_id AND p.tenant_id = p_tenant_id
        LEFT JOIN public.project_memberships AS pm
            ON pm.tenant_id = p_tenant_id AND pm.project_id = p_project_id AND pm.user_id = u.id
        WHERE u.id = p_user_id
        LIMIT 1;
    $$;
    """,
    "ALTER FUNCTION public.app_verify_access_context(uuid, uuid, uuid, uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_verify_access_context(uuid, uuid, uuid, uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_verify_access_context(uuid, uuid, uuid, uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_list_my_tenants(p_user_id uuid)
    RETURNS TABLE (
        id uuid,
        slug varchar,
        name varchar,
        status varchar,
        role varchar,
        revision integer,
        created_at timestamptz
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        SELECT
            t.id,
            t.slug,
            t.name,
            t.status,
            tm.role,
            t.revision,
            t.created_at
        FROM public.tenant_memberships AS tm
        JOIN public.tenants AS t ON t.id = tm.tenant_id
        WHERE tm.user_id = p_user_id
          AND tm.status = 'active'
          AND t.status = 'active'
        ORDER BY t.created_at ASC, t.id ASC;
    $$;
    """,
    "ALTER FUNCTION public.app_list_my_tenants(uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_list_my_tenants(uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_list_my_tenants(uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_list_my_projects(p_user_id uuid, p_tenant_id uuid)
    RETURNS TABLE (
        id uuid,
        tenant_id uuid,
        name varchar,
        description text,
        status varchar,
        project_role varchar,
        revision integer,
        created_at timestamptz
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        SELECT
            p.id,
            p.tenant_id,
            p.name,
            p.description,
            p.status,
            pm.role AS project_role,
            p.revision,
            p.created_at
        FROM public.projects AS p
        JOIN public.tenants AS t ON t.id = p.tenant_id
        JOIN public.tenant_memberships AS tm
            ON tm.tenant_id = p.tenant_id AND tm.user_id = p_user_id AND tm.status = 'active'
        LEFT JOIN public.project_memberships AS pm
            ON pm.tenant_id = p.tenant_id AND pm.project_id = p.id AND pm.user_id = p_user_id
        WHERE p.tenant_id = p_tenant_id
          AND t.status = 'active'
          AND p.status = 'active'
          AND (
              tm.role IN ('tenant_owner', 'tenant_admin')
              OR (pm.id IS NOT NULL AND pm.status = 'active')
          )
        ORDER BY p.created_at ASC, p.id ASC;
    $$;
    """,
    "ALTER FUNCTION public.app_list_my_projects(uuid, uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_list_my_projects(uuid, uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_list_my_projects(uuid, uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_get_tenant_member_profiles(
        p_tenant_id uuid,
        p_user_ids uuid[]
    )
    RETURNS TABLE (
        user_id uuid,
        email_norm varchar,
        username varchar
    )
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        SELECT u.id AS user_id, u.email_norm, u.username
        FROM public.tenant_memberships AS tm
        JOIN public.users AS u ON u.id = tm.user_id
        WHERE tm.tenant_id = p_tenant_id
          AND tm.user_id = ANY(p_user_ids);
    $$;
    """,
    "ALTER FUNCTION public.app_get_tenant_member_profiles(uuid, uuid[]) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_get_tenant_member_profiles(uuid, uuid[]) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_get_tenant_member_profiles(uuid, uuid[]) TO automind_api;",
    """
    CREATE FUNCTION public.app_revoke_tenant_member_projects(p_tenant_id uuid, p_user_id uuid)
    RETURNS integer
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_count integer;
    BEGIN
        DELETE FROM public.project_memberships
        WHERE tenant_id = p_tenant_id
          AND user_id = p_user_id;
        GET DIAGNOSTICS v_count = ROW_COUNT;
        RETURN v_count;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_revoke_tenant_member_projects(uuid, uuid) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_revoke_tenant_member_projects(uuid, uuid) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_revoke_tenant_member_projects(uuid, uuid) TO automind_api;",
    """
    CREATE FUNCTION public.app_change_local_password(
        p_user_id uuid,
        p_new_password_hash text
    )
    RETURNS boolean
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_updated integer;
    BEGIN
        UPDATE public.user_identities
        SET password_hash = p_new_password_hash
        WHERE user_id = p_user_id
          AND provider = 'local'
          AND status = 'active';
        GET DIAGNOSTICS v_updated = ROW_COUNT;
        RETURN v_updated > 0;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_change_local_password(uuid, text) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_change_local_password(uuid, text) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_change_local_password(uuid, text) TO automind_api;",
    """
    CREATE FUNCTION public.app_platform_create_user(
        p_email_norm varchar,
        p_username varchar,
        p_password_hash text
    )
    RETURNS TABLE (
        id uuid,
        email_norm varchar,
        username varchar,
        status varchar,
        revision integer,
        created_at timestamptz
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_user_id uuid;
    BEGIN
        INSERT INTO public.users (email_norm, username, status)
        VALUES (p_email_norm, p_username, 'active')
        RETURNING users.id INTO v_user_id;

        INSERT INTO public.user_identities (user_id, provider, issuer, subject, password_hash, status)
        VALUES (v_user_id, 'local', 'local', p_email_norm, p_password_hash, 'active');

        RETURN QUERY
        SELECT u.id, u.email_norm, u.username, u.status, u.revision, u.created_at
        FROM public.users AS u
        WHERE u.id = v_user_id;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_platform_create_user(varchar, varchar, text) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_platform_create_user(varchar, varchar, text) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_platform_create_user(varchar, varchar, text) TO automind_api;",
    """
    CREATE FUNCTION public.app_platform_update_user_status(
        p_user_id uuid,
        p_status varchar,
        p_expected_revision integer
    )
    RETURNS TABLE (
        outcome varchar,
        id uuid,
        email_norm varchar,
        username varchar,
        status varchar,
        revision integer,
        created_at timestamptz
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_current_rev integer;
    BEGIN
        SELECT u.revision INTO v_current_rev
        FROM public.users AS u
        WHERE u.id = p_user_id
        FOR UPDATE;

        IF v_current_rev IS NULL THEN
            RETURN QUERY
            SELECT 'not_found'::varchar, NULL::uuid, NULL::varchar, NULL::varchar, NULL::varchar, NULL::integer, NULL::timestamptz;
            RETURN;
        END IF;

        IF v_current_rev <> p_expected_revision THEN
            RETURN QUERY
            SELECT 'mismatch'::varchar, NULL::uuid, NULL::varchar, NULL::varchar, NULL::varchar, NULL::integer, NULL::timestamptz;
            RETURN;
        END IF;

        UPDATE public.users AS u
        SET status = p_status,
            revision = u.revision + 1,
            updated_at = now()
        WHERE u.id = p_user_id;

        IF p_status = 'disabled' THEN
            UPDATE public.auth_sessions
            SET revoked_at = COALESCE(revoked_at, now())
            WHERE user_id = p_user_id AND revoked_at IS NULL;
        END IF;

        RETURN QUERY
        SELECT 'ok'::varchar, u.id, u.email_norm, u.username, u.status, u.revision, u.created_at
        FROM public.users AS u
        WHERE u.id = p_user_id;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_platform_update_user_status(uuid, varchar, integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_platform_update_user_status(uuid, varchar, integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_platform_update_user_status(uuid, varchar, integer) TO automind_api;",
    """
    CREATE FUNCTION public.app_record_security_event(
        p_tenant_id uuid,
        p_project_id uuid,
        p_actor_id uuid,
        p_action varchar,
        p_resource_type varchar,
        p_resource_id uuid,
        p_result varchar,
        p_request_id varchar,
        p_metadata jsonb
    )
    RETURNS uuid
    LANGUAGE sql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
        INSERT INTO public.audit_events (
            tenant_id, project_id, actor_id, action,
            resource_type, resource_id, result, request_id, metadata_json
        )
        VALUES (
            p_tenant_id, p_project_id, p_actor_id, p_action,
            p_resource_type, p_resource_id, p_result, p_request_id, COALESCE(p_metadata, '{}'::jsonb)
        )
        RETURNING id;
    $$;
    """,
    "ALTER FUNCTION public.app_record_security_event(uuid, uuid, uuid, varchar, varchar, uuid, varchar, varchar, jsonb) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_record_security_event(uuid, uuid, uuid, varchar, varchar, uuid, varchar, varchar, jsonb) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_record_security_event(uuid, uuid, uuid, varchar, varchar, uuid, varchar, varchar, jsonb) TO automind_api, automind_worker;",
    """
    CREATE FUNCTION public.app_execute_purge_batch(p_batch_limit integer DEFAULT 500)
    RETURNS TABLE (
        purged_idempotency_count integer,
        purged_session_count integer
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public, pg_temp
    AS $$
    DECLARE
        v_idem_count integer;
        v_sess_count integer;
    BEGIN
        WITH victim_idem AS (
            SELECT id FROM public.idempotency_records
            WHERE expires_at < now()
            ORDER BY expires_at ASC
            LIMIT p_batch_limit
        ),
        deleted_idem AS (
            DELETE FROM public.idempotency_records ir
            USING victim_idem v
            WHERE ir.id = v.id
            RETURNING ir.id
        )
        SELECT count(*)::integer INTO v_idem_count FROM deleted_idem;

        WITH victim_sess AS (
            SELECT id FROM public.auth_sessions
            WHERE (expires_at < now() - interval '7 days')
               OR (revoked_at IS NOT NULL AND revoked_at < now() - interval '7 days')
            ORDER BY created_at ASC
            LIMIT p_batch_limit
        ),
        deleted_sess AS (
            DELETE FROM public.auth_sessions s
            USING victim_sess v
            WHERE s.id = v.id
            RETURNING s.id
        )
        SELECT count(*)::integer INTO v_sess_count FROM deleted_sess;

        RETURN QUERY SELECT v_idem_count, v_sess_count;
    END;
    $$;
    """,
    "ALTER FUNCTION public.app_execute_purge_batch(integer) OWNER TO automind_definer;",
    "REVOKE ALL ON FUNCTION public.app_execute_purge_batch(integer) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION public.app_execute_purge_batch(integer) TO automind_worker;",
)


DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP FUNCTION IF EXISTS public.app_execute_purge_batch(integer);",
    "DROP FUNCTION IF EXISTS public.app_record_security_event(uuid, uuid, uuid, varchar, varchar, uuid, varchar, varchar, jsonb);",
    "DROP FUNCTION IF EXISTS public.app_platform_update_user_status(uuid, varchar, integer);",
    "DROP FUNCTION IF EXISTS public.app_platform_create_user(varchar, varchar, text);",
    "DROP FUNCTION IF EXISTS public.app_change_local_password(uuid, text);",
    "DROP FUNCTION IF EXISTS public.app_revoke_tenant_member_projects(uuid, uuid);",
    "DROP FUNCTION IF EXISTS public.app_get_tenant_member_profiles(uuid, uuid[]);",
    "DROP FUNCTION IF EXISTS public.app_list_my_projects(uuid, uuid);",
    "DROP FUNCTION IF EXISTS public.app_list_my_tenants(uuid);",
    "DROP FUNCTION IF EXISTS public.app_verify_access_context(uuid, uuid, uuid, uuid);",
    "DROP FUNCTION IF EXISTS public.app_revoke_all_user_sessions(uuid);",
    "DROP FUNCTION IF EXISTS public.app_revoke_other_families(uuid, uuid);",
    "DROP FUNCTION IF EXISTS public.app_revoke_session_family(uuid);",
    "DROP FUNCTION IF EXISTS public.app_rotate_auth_session(uuid, varchar, varchar, timestamptz);",
    "DROP FUNCTION IF EXISTS public.app_lookup_refresh_session(varchar);",
    "DROP FUNCTION IF EXISTS public.app_create_auth_session(uuid, uuid, varchar, varchar, timestamptz);",
    "DROP FUNCTION IF EXISTS public.app_record_login_attempt(uuid, boolean, integer, integer);",
    "DROP FUNCTION IF EXISTS public.app_lookup_identity_for_login(varchar, varchar, varchar);",
    "DROP TABLE IF EXISTS public.audit_events CASCADE;",
    "DROP TABLE IF EXISTS public.idempotency_records CASCADE;",
    "DROP TABLE IF EXISTS public.project_memberships CASCADE;",
    "DROP TABLE IF EXISTS public.projects CASCADE;",
    "DROP TABLE IF EXISTS public.tenant_memberships CASCADE;",
    "DROP TABLE IF EXISTS public.tenants CASCADE;",
    "DROP TABLE IF EXISTS public.platform_roles CASCADE;",
    "DROP TABLE IF EXISTS public.auth_sessions CASCADE;",
    "DROP TABLE IF EXISTS public.user_identities CASCADE;",
    "DROP TABLE IF EXISTS public.users CASCADE;",
    "REVOKE USAGE ON SCHEMA public FROM automind_definer;",
    "DROP ROLE IF EXISTS automind_definer;",
)


def upgrade() -> None:
    _exec_all(UPGRADE_STATEMENTS)


def downgrade() -> None:
    _exec_all(DOWNGRADE_STATEMENTS)
