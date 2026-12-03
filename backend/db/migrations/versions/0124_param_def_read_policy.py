"""Method-param read policy: replace the always-true RLS on analysis_param_defs.

Revision ID: 0124_param_def_read_policy
Revises: 0123_login_throttle_by_source

0072 gave analysis_param_defs one ``FOR ALL`` policy of
``is_admin() OR current_user_id() IS NOT NULL``. current_user_id() never
returns NULL (it falls back to the zero UUID), so any session connected as
lims_app, including a Client, could read and write every method parameter.

* SELECT: admin, or a non-Client user holding config:edit or test:assign
  (``has_param_def_read``). Matches ``require_param_def_read``. The seeded
  Client role still holds test:assign, so it is refused by role name.
* INSERT / UPDATE / DELETE: admin or config:edit. Matches the PUT route.

Nothing is rewritten or deleted. Downgrade restores the 0072 policy.
"""

from __future__ import annotations

from alembic import op

revision = "0124_param_def_read_policy"
down_revision = "0123_login_throttle_by_source"
branch_labels = None
depends_on = None

_TABLE = "analysis_param_defs"
_CONFIG_EDIT = "is_admin() OR has_config_edit()"
_READ = "is_admin() OR has_param_def_read()"
_0072_POLICY = "is_admin() OR current_user_id() IS NOT NULL"

_READ_FN = """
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


def upgrade() -> None:
    op.execute(_READ_FN)
    op.execute("REVOKE EXECUTE ON FUNCTION public.has_param_def_read() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION public.has_param_def_read() TO lims_app")

    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {_TABLE}_access ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_TABLE}_select ON {_TABLE} FOR SELECT USING ({_READ})"
    )
    op.execute(
        f"CREATE POLICY {_TABLE}_insert ON {_TABLE} FOR INSERT "
        f"WITH CHECK ({_CONFIG_EDIT})"
    )
    op.execute(
        f"CREATE POLICY {_TABLE}_update ON {_TABLE} FOR UPDATE "
        f"USING ({_CONFIG_EDIT}) WITH CHECK ({_CONFIG_EDIT})"
    )
    op.execute(
        f"CREATE POLICY {_TABLE}_delete ON {_TABLE} FOR DELETE "
        f"USING ({_CONFIG_EDIT})"
    )


def downgrade() -> None:
    for command in ("select", "insert", "update", "delete"):
        op.execute(f"DROP POLICY IF EXISTS {_TABLE}_{command} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_TABLE}_access ON {_TABLE} FOR ALL "
        f"USING ({_0072_POLICY}) WITH CHECK ({_0072_POLICY})"
    )
    op.execute("DROP FUNCTION IF EXISTS public.has_param_def_read()")
