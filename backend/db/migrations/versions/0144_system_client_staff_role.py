"""System client access requires a lab staff role.

Revision ID: 0144_system_client_staff_role
Revises: 0143_container_names_client

``client_projects_access``, ``clients_access``, ``has_project_access``, and
``creator_may_fill_container`` treated every user whose ``client_id`` is the
System client as a lab employee and never looked at the role. A Client-role
(portal) account on the System client therefore listed every organization's
client projects, client rows, and projects.

``is_system_client_staff()`` returns true only for a System client user whose
active role is Administrator, Lab Manager, or Lab Technician (the roles
``has_experiment_access`` already treats as lab staff). The four places above
use it in place of the bare ``client_id`` comparison. Other roles on the
System client fall through to the same rules as any other client's users.

No rows are changed. Downgrade restores the previous definitions.
"""

from __future__ import annotations

from alembic import op

revision = "0144_system_client_staff_role"
down_revision = "0143_container_names_client"
branch_labels = None
depends_on = None


SYSTEM_CLIENT_ID = "00000000-0000-0000-0000-000000000001"

_IS_SYSTEM_CLIENT_STAFF = f"""
CREATE OR REPLACE FUNCTION public.is_system_client_staff()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public.users u
        JOIN public.roles r ON r.id = u.role_id
        WHERE u.id = public.current_user_id()
          AND u.client_id = '{SYSTEM_CLIENT_ID}'::UUID
          AND r.active = true
          AND r.name IN ('Administrator', 'Lab Manager', 'Lab Technician')
    );
$$;
"""

_CLIENT_PROJECTS_USING = """
    is_admin()
    OR EXISTS (
        SELECT 1 FROM users u
        WHERE u.id = current_user_id()
        AND u.client_id = client_projects.client_id
    )
    OR (is_system_client_staff() AND client_projects.active = true)
"""

_CLIENT_PROJECTS_USING_0029 = f"""
    is_admin()
    OR EXISTS (
        SELECT 1 FROM users u
        WHERE u.id = current_user_id()
        AND u.client_id = client_projects.client_id
    )
    OR EXISTS (
        SELECT 1 FROM users u
        WHERE u.id = current_user_id()
        AND u.client_id = '{SYSTEM_CLIENT_ID}'::UUID
        AND client_projects.active = true
    )
"""

_CLIENTS_USING = f"""
    is_admin() = true
    OR is_system_client_staff()
    OR EXISTS (
        SELECT 1 FROM users u
        WHERE u.id = current_user_id()
        AND u.client_id IS NOT NULL
        AND u.client_id != '{SYSTEM_CLIENT_ID}'::UUID
        AND u.client_id = clients.id
    )
"""

_CLIENTS_USING_0030 = f"""
    is_admin() = true
    OR EXISTS (
        SELECT 1 FROM users u
        WHERE u.id = current_user_id()
        AND u.client_id = '{SYSTEM_CLIENT_ID}'::UUID
    )
    OR EXISTS (
        SELECT 1 FROM users u
        WHERE u.id = current_user_id()
        AND u.client_id IS NOT NULL
        AND u.client_id != '{SYSTEM_CLIENT_ID}'::UUID
        AND u.client_id = clients.id
    )
"""


def _has_project_access(system_branch: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.has_project_access(project_uuid UUID)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    project_client_project_id UUID;
    project_client_id UUID;
    user_client_id UUID;
    user_role TEXT;
    user_role_active BOOLEAN;
    system_client_id UUID;
BEGIN
    IF is_admin() THEN
        RETURN TRUE;
    END IF;

    system_client_id := '{SYSTEM_CLIENT_ID}'::UUID;

    SELECT u.client_id, r.name, r.active
      INTO user_client_id, user_role, user_role_active
      FROM users u
      JOIN roles r ON r.id = u.role_id
     WHERE u.id = current_user_id();

    -- An inactive role grants nothing: not the System-client pass, not the
    -- Client tenant match, not project_users assignment.
    IF user_role_active IS NOT TRUE THEN
        RETURN FALSE;
    END IF;

    -- Org-wide lab employees on System client
    IF {system_branch} THEN
        RETURN TRUE;
    END IF;

    SELECT p.client_project_id, p.client_id
      INTO project_client_project_id, project_client_id
      FROM projects p
     WHERE p.id = project_uuid;

    -- Client-role portal: tenant isolation via client_projects / same client
    IF user_role = 'Client' THEN
        IF project_client_project_id IS NOT NULL AND user_client_id IS NOT NULL THEN
            IF EXISTS (
                SELECT 1 FROM client_projects cp
                WHERE cp.id = project_client_project_id
                  AND cp.client_id = user_client_id
            ) THEN
                RETURN TRUE;
            END IF;
        END IF;

        IF project_client_id IS NOT NULL AND user_client_id IS NOT NULL THEN
            IF project_client_id = user_client_id THEN
                RETURN TRUE;
            END IF;
        END IF;

        RETURN EXISTS (
            SELECT 1 FROM project_users pu
            WHERE pu.project_id = project_uuid
              AND pu.user_id = current_user_id()
        );
    END IF;

    -- Lab Technician / Lab Manager / other: assignment via project_users only
    RETURN EXISTS (
        SELECT 1 FROM project_users pu
        WHERE pu.project_id = project_uuid
          AND pu.user_id = current_user_id()
    );
END;
$$;
"""


_HAS_PROJECT_ACCESS = _has_project_access(
    "user_client_id = system_client_id "
    "AND user_role IN ('Administrator', 'Lab Manager', 'Lab Technician')"
)
_HAS_PROJECT_ACCESS_0140 = _has_project_access("user_client_id = system_client_id")


def _creator_may_fill_container(system_branch: str) -> str:
    return f"""
CREATE OR REPLACE FUNCTION public.creator_may_fill_container(container_uuid UUID, creator_uuid UUID)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    actor UUID := public.current_user_id();
BEGIN
    IF creator_uuid IS NULL OR creator_uuid IS DISTINCT FROM actor THEN
        RETURN FALSE;
    END IF;

    -- A stored row must also be the caller's. During INSERT ... RETURNING the
    -- row is not stored yet, so only the stamped creator is checked.
    IF EXISTS (
        SELECT 1 FROM public.containers k
        WHERE k.id = container_uuid
          AND k.created_by IS DISTINCT FROM actor
    ) THEN
        RETURN FALSE;
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.contents c WHERE c.container_id = container_uuid
    ) THEN
        RETURN FALSE;
    END IF;

    IF public.is_admin() THEN
        RETURN TRUE;
    END IF;

    IF {system_branch} THEN
        RETURN TRUE;
    END IF;

    RETURN EXISTS (
        SELECT 1 FROM public.projects p
        WHERE public.has_project_access(p.id)
    );
END;
$$;
"""


_CREATOR_MAY_FILL_CONTAINER = _creator_may_fill_container(
    "public.is_system_client_staff()"
)
_CREATOR_MAY_FILL_CONTAINER_0140 = _creator_may_fill_container(
    f"""EXISTS (
        SELECT 1 FROM public.users u
        JOIN public.roles r ON r.id = u.role_id
        WHERE u.id = actor
          AND r.active = true
          AND u.client_id = '{SYSTEM_CLIENT_ID}'::UUID
    )"""
)


def _alter_policies(client_projects_using: str, clients_using: str) -> None:
    op.execute(
        "ALTER POLICY client_projects_access ON client_projects "
        f"USING ({client_projects_using})"
    )
    op.execute(f"ALTER POLICY clients_access ON clients USING ({clients_using})")


def upgrade() -> None:
    op.execute(_IS_SYSTEM_CLIENT_STAFF)
    op.execute(_HAS_PROJECT_ACCESS)
    op.execute(_CREATOR_MAY_FILL_CONTAINER)
    _alter_policies(_CLIENT_PROJECTS_USING, _CLIENTS_USING)


def downgrade() -> None:
    _alter_policies(_CLIENT_PROJECTS_USING_0029, _CLIENTS_USING_0030)
    op.execute(_CREATOR_MAY_FILL_CONTAINER_0140)
    op.execute(_HAS_PROJECT_ACCESS_0140)
    op.execute("DROP FUNCTION IF EXISTS public.is_system_client_staff()")
