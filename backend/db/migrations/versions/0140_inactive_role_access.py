"""An inactive role stops granting access in SQL helpers and RLS policies.

Revision ID: 0140_inactive_role_access
Revises: 0139_project_names_visible_scope

The helpers that grant access by role name (``is_admin``,
``is_lab_manager_or_admin``, ``has_experiment_access``,
``has_workflow_template_access``, ``has_project_access``,
``has_param_def_read``) and the ones that grant through the role's
permissions (``has_config_edit``, ``has_workflow_execute``) read the
caller's role row but never its ``active`` flag. A user on a role an
administrator turned off kept that role's access, and an inactive
``Administrator`` role was still administrator in every policy.

Each helper now requires the caller's own role row to be active, and a
permission only counts when it is attached to that same active row.
``creator_may_fill_container`` gives System-client staff its lab-wide pass
only while their role is active. Policies that inline the same role or
permission lookup (``help_entries`` role filter, the ``config:edit``
policies on configuration, vendor, reagent, instrument, and CRO tables)
get the same condition.

An unknown caller keeps the result it had before (NULL from the name
helpers), so maintenance sessions with no user are unaffected.

No rows are changed. Downgrade restores the 0138 definitions.
"""

from __future__ import annotations

from alembic import op

revision = "0140_inactive_role_access"
down_revision = "0139_project_names_visible_scope"
branch_labels = None
depends_on = None


_IS_ADMIN = """
CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    user_role_name TEXT;
    user_role_active BOOLEAN;
BEGIN
    SELECT r.name, r.active INTO user_role_name, user_role_active
    FROM users u
    JOIN roles r ON u.role_id = r.id
    WHERE u.id = current_user_id();

    RETURN user_role_name = 'Administrator' AND user_role_active;
END;
$$;
"""

_IS_LAB_MANAGER_OR_ADMIN = """
CREATE OR REPLACE FUNCTION public.is_lab_manager_or_admin()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    user_role_name TEXT;
    user_role_active BOOLEAN;
BEGIN
    SELECT r.name, r.active INTO user_role_name, user_role_active
    FROM public.users u
    JOIN public.roles r ON u.role_id = r.id
    WHERE u.id = public.current_user_id();
    RETURN user_role_name IN ('Administrator', 'Lab Manager') AND user_role_active;
END;
$$;
"""

_HAS_EXPERIMENT_ACCESS = """
CREATE OR REPLACE FUNCTION public.has_experiment_access()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    user_role_name TEXT;
    user_role_active BOOLEAN;
BEGIN
    IF is_admin() THEN
        RETURN TRUE;
    END IF;
    SELECT r.name, r.active INTO user_role_name, user_role_active
    FROM users u
    JOIN roles r ON u.role_id = r.id
    WHERE u.id = current_user_id();
    RETURN user_role_name IN ('Administrator', 'Lab Manager', 'Lab Technician')
        AND user_role_active;
END;
$$;
"""

_HAS_WORKFLOW_TEMPLATE_ACCESS = """
CREATE OR REPLACE FUNCTION public.has_workflow_template_access()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    user_role_name TEXT;
    user_role_active BOOLEAN;
BEGIN
    IF is_admin() THEN
        RETURN TRUE;
    END IF;
    SELECT r.name, r.active INTO user_role_name, user_role_active
    FROM users u
    JOIN roles r ON u.role_id = r.id
    WHERE u.id = current_user_id();
    RETURN user_role_name IN ('Administrator', 'Lab Manager', 'Lab Technician')
        AND user_role_active;
END;
$$;
"""

_HAS_CONFIG_EDIT = """
CREATE OR REPLACE FUNCTION public.has_config_edit()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM public.users u
        JOIN public.roles r ON r.id = u.role_id
        JOIN public.role_permissions rp ON rp.role_id = r.id
        JOIN public.permissions p ON p.id = rp.permission_id
        WHERE u.id = public.current_user_id()
          AND r.active = true
          AND p.name = 'config:edit'
          AND p.active = true
    );
END;
$$;
"""

_HAS_WORKFLOW_EXECUTE = """
CREATE OR REPLACE FUNCTION public.has_workflow_execute()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM users u
        JOIN roles r ON r.id = u.role_id
        JOIN role_permissions rp ON rp.role_id = r.id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE u.id = current_user_id()
        AND r.active = true
        AND p.name = 'workflow:execute'
        AND p.active = true
    );
END;
$$;
"""

_HAS_PARAM_DEF_READ = """
CREATE OR REPLACE FUNCTION public.has_param_def_read()
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM public.users u
        JOIN public.roles r ON r.id = u.role_id
        JOIN public.role_permissions rp ON rp.role_id = r.id
        JOIN public.permissions p ON p.id = rp.permission_id
        WHERE u.id = public.current_user_id()
          AND r.active = true
          AND r.name <> 'Client'
          AND p.name IN ('config:edit', 'test:assign')
          AND p.active = true
    );
END;
$$;
"""

_HAS_PROJECT_ACCESS = """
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

    system_client_id := '00000000-0000-0000-0000-000000000001'::UUID;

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
    IF user_client_id = system_client_id THEN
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

_CREATOR_MAY_FILL_CONTAINER = """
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

    IF EXISTS (
        SELECT 1 FROM public.users u
        JOIN public.roles r ON r.id = u.role_id
        WHERE u.id = actor
          AND r.active = true
          AND u.client_id = '00000000-0000-0000-0000-000000000001'::UUID
    ) THEN
        RETURN TRUE;
    END IF;

    RETURN EXISTS (
        SELECT 1 FROM public.projects p
        WHERE public.has_project_access(p.id)
    );
END;
$$;
"""

_UPGRADE_FUNCTIONS = (
    _IS_ADMIN,
    _IS_LAB_MANAGER_OR_ADMIN,
    _HAS_EXPERIMENT_ACCESS,
    _HAS_WORKFLOW_TEMPLATE_ACCESS,
    _HAS_CONFIG_EDIT,
    _HAS_WORKFLOW_EXECUTE,
    _HAS_PARAM_DEF_READ,
    _HAS_PROJECT_ACCESS,
    _CREATOR_MAY_FILL_CONTAINER,
)


_CONFIG_EDIT_0138 = (
    "EXISTS (SELECT 1 FROM users u "
    "JOIN role_permissions rp ON rp.role_id = u.role_id "
    "JOIN permissions p ON p.id = rp.permission_id "
    "WHERE u.id = current_user_id() "
    "AND p.name = 'config:edit' AND p.active = true)"
)
_CONFIG_EDIT = (
    "EXISTS (SELECT 1 FROM users u "
    "JOIN roles r ON r.id = u.role_id "
    "JOIN role_permissions rp ON rp.role_id = r.id "
    "JOIN permissions p ON p.id = rp.permission_id "
    "WHERE u.id = current_user_id() AND r.active = true "
    "AND p.name = 'config:edit' AND p.active = true)"
)
_AGENT_SETTINGS_0138 = (
    "EXISTS (SELECT 1 FROM users u "
    "JOIN role_permissions rp ON rp.role_id = u.role_id "
    "JOIN permissions p ON p.id = rp.permission_id "
    "WHERE u.id = current_user_id() "
    "AND u.client_id = configuring_agent_settings.client_id "
    "AND p.name = 'config:edit' AND p.active = true)"
)
_AGENT_SETTINGS = (
    "EXISTS (SELECT 1 FROM users u "
    "JOIN roles r ON r.id = u.role_id "
    "JOIN role_permissions rp ON rp.role_id = r.id "
    "JOIN permissions p ON p.id = rp.permission_id "
    "WHERE u.id = current_user_id() AND r.active = true "
    "AND u.client_id = configuring_agent_settings.client_id "
    "AND p.name = 'config:edit' AND p.active = true)"
)
_HELP_0138 = (
    "active = true AND (is_admin() OR role_filter IS NULL OR EXISTS ("
    "SELECT 1 FROM users u JOIN roles r ON u.role_id = r.id "
    "WHERE u.id = current_user_id() AND r.name = help_entries.role_filter))"
)
_HELP = (
    "active = true AND (is_admin() OR role_filter IS NULL OR EXISTS ("
    "SELECT 1 FROM users u JOIN roles r ON u.role_id = r.id "
    "WHERE u.id = current_user_id() AND r.active = true "
    "AND r.name = help_entries.role_filter))"
)

_CONFIG_EDIT_TABLES = (
    "configurations",
    "configuration_documents",
    "configuration_chunks",
    "configuration_runs",
    "configuration_steps",
    "configuration_items",
)
_CATALOG_TABLES = (
    "vendors",
    "reagents",
    "reagent_vendors",
    "reagent_lots",
    "instruments",
    "cro_sources",
    "instrument_downtime",
)


def _catalog(config_edit: str) -> str:
    return f"is_admin() OR has_experiment_access() OR {config_edit}"


def _alter_policies(config_edit: str, agent_settings: str, help_filter: str) -> None:
    for table in _CONFIG_EDIT_TABLES:
        op.execute(
            f"ALTER POLICY {table}_config_edit ON {table} "
            f"USING ({config_edit}) WITH CHECK ({config_edit})"
        )
    for table in _CATALOG_TABLES:
        expr = _catalog(config_edit)
        op.execute(
            f"ALTER POLICY {table}_access ON {table} "
            f"USING ({expr}) WITH CHECK ({expr})"
        )
    op.execute(
        "ALTER POLICY configuring_agent_settings_own_client ON configuring_agent_settings "
        f"USING ({agent_settings}) WITH CHECK ({agent_settings})"
    )
    op.execute(f"ALTER POLICY help_entries_access ON help_entries USING ({help_filter})")


def upgrade() -> None:
    for definition in _UPGRADE_FUNCTIONS:
        op.execute(definition)
    _alter_policies(_CONFIG_EDIT, _AGENT_SETTINGS, _HELP)


_IS_ADMIN_0138 = """
CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    user_role_name TEXT;
BEGIN
    SELECT r.name INTO user_role_name
    FROM users u
    JOIN roles r ON u.role_id = r.id
    WHERE u.id = current_user_id();

    RETURN user_role_name = 'Administrator';
END;
$$;
"""

_IS_LAB_MANAGER_OR_ADMIN_0138 = """
CREATE OR REPLACE FUNCTION public.is_lab_manager_or_admin()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    user_role_name TEXT;
BEGIN
    SELECT r.name INTO user_role_name
    FROM public.users u
    JOIN public.roles r ON u.role_id = r.id
    WHERE u.id = public.current_user_id();
    RETURN user_role_name IN ('Administrator', 'Lab Manager');
END;
$$;
"""

_HAS_EXPERIMENT_ACCESS_0138 = """
CREATE OR REPLACE FUNCTION public.has_experiment_access()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    user_role_name TEXT;
BEGIN
    IF is_admin() THEN
        RETURN TRUE;
    END IF;
    SELECT r.name INTO user_role_name
    FROM users u
    JOIN roles r ON u.role_id = r.id
    WHERE u.id = current_user_id();
    RETURN user_role_name IN ('Administrator', 'Lab Manager', 'Lab Technician');
END;
$$;
"""

_HAS_WORKFLOW_TEMPLATE_ACCESS_0138 = """
CREATE OR REPLACE FUNCTION public.has_workflow_template_access()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
DECLARE
    user_role_name TEXT;
BEGIN
    IF is_admin() THEN
        RETURN TRUE;
    END IF;
    SELECT r.name INTO user_role_name
    FROM users u
    JOIN roles r ON u.role_id = r.id
    WHERE u.id = current_user_id();
    RETURN user_role_name IN ('Administrator', 'Lab Manager', 'Lab Technician');
END;
$$;
"""

_HAS_CONFIG_EDIT_0138 = """
CREATE OR REPLACE FUNCTION public.has_config_edit()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM public.users u
        JOIN public.role_permissions rp ON rp.role_id = u.role_id
        JOIN public.permissions p ON p.id = rp.permission_id
        WHERE u.id = public.current_user_id()
          AND p.name = 'config:edit'
          AND p.active = true
    );
END;
$$;
"""

_HAS_WORKFLOW_EXECUTE_0138 = """
CREATE OR REPLACE FUNCTION public.has_workflow_execute()
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM users u
        JOIN role_permissions rp ON rp.role_id = u.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE u.id = current_user_id()
        AND p.name = 'workflow:execute'
        AND p.active = true
    );
END;
$$;
"""

_HAS_PARAM_DEF_READ_0138 = """
CREATE OR REPLACE FUNCTION public.has_param_def_read()
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN EXISTS (
        SELECT 1
        FROM public.users u
        JOIN public.roles r ON r.id = u.role_id
        JOIN public.role_permissions rp ON rp.role_id = u.role_id
        JOIN public.permissions p ON p.id = rp.permission_id
        WHERE u.id = public.current_user_id()
          AND r.name <> 'Client'
          AND p.name IN ('config:edit', 'test:assign')
          AND p.active = true
    );
END;
$$;
"""

_HAS_PROJECT_ACCESS_0138 = """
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
    system_client_id UUID;
BEGIN
    IF is_admin() THEN
        RETURN TRUE;
    END IF;

    system_client_id := '00000000-0000-0000-0000-000000000001'::UUID;

    SELECT u.client_id, r.name
      INTO user_client_id, user_role
      FROM users u
      JOIN roles r ON r.id = u.role_id
     WHERE u.id = current_user_id();

    -- Org-wide lab employees on System client
    IF user_client_id = system_client_id THEN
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

_CREATOR_MAY_FILL_CONTAINER_0138 = """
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

    IF EXISTS (
        SELECT 1 FROM public.users u
        WHERE u.id = actor
          AND u.client_id = '00000000-0000-0000-0000-000000000001'::UUID
    ) THEN
        RETURN TRUE;
    END IF;

    RETURN EXISTS (
        SELECT 1 FROM public.projects p
        WHERE public.has_project_access(p.id)
    );
END;
$$;
"""

_DOWNGRADE_FUNCTIONS = (
    _IS_ADMIN_0138,
    _IS_LAB_MANAGER_OR_ADMIN_0138,
    _HAS_EXPERIMENT_ACCESS_0138,
    _HAS_WORKFLOW_TEMPLATE_ACCESS_0138,
    _HAS_CONFIG_EDIT_0138,
    _HAS_WORKFLOW_EXECUTE_0138,
    _HAS_PARAM_DEF_READ_0138,
    _HAS_PROJECT_ACCESS_0138,
    _CREATOR_MAY_FILL_CONTAINER_0138,
)


def downgrade() -> None:
    _alter_policies(_CONFIG_EDIT_0138, _AGENT_SETTINGS_0138, _HELP_0138)
    for definition in _DOWNGRADE_FUNCTIONS:
        op.execute(definition)
