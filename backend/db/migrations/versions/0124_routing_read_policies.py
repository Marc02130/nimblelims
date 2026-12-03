"""Routing read policies: limit routing_map and step accepted types to lab roles.

Revision ID: 0124_routing_read_policies
Revises: 0123_login_throttle_by_source

0073 gave routing_map and eln_process_definition_step_accepted_sample_types
one ``FOR ALL USING (is_admin() OR current_user_id() IS NOT NULL)`` policy.
current_user_id() substituted a nil id when app.current_user_id was blank or
unset, so the clause was always true and any session connected as lims_app
(including a Client, or one with no user) could read and write every row.

* routing_map / step accepted sample types: every command needs a lab role
  that runs work (has_experiment_access) or edits config (has_config_edit).
  Matches ``require_routing_read`` on the GET routes. Writes stay app-gated
  by config:edit (map) and experiment:manage (accepted types, map sync).
* current_user_id() returns NULL when the setting is blank or unset, so an
  empty setting no longer counts as a user in any policy.

Nothing is rewritten or deleted. Downgrade restores the 0073 policies and
the 0117 current_user_id().
"""

from __future__ import annotations

from alembic import op

revision = "0124_routing_read_policies"
down_revision = "0123_login_throttle_by_source"
branch_labels = None
depends_on = None

_LAB_ROUTING = "is_admin() OR has_experiment_access() OR has_config_edit()"
_OPEN_0073 = "is_admin() OR current_user_id() IS NOT NULL"

_POLICIES = (
    ("routing_map", "routing_map_access"),
    (
        "eln_process_definition_step_accepted_sample_types",
        "step_accepted_sample_types_access",
    ),
)

_CURRENT_USER_ID_FN = """
CREATE OR REPLACE FUNCTION public.current_user_id()
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN NULLIF(current_setting('app.current_user_id', true), '')::UUID;
END;
$$;
"""

_0117_CURRENT_USER_ID_FN = """
CREATE OR REPLACE FUNCTION public.current_user_id()
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN COALESCE(
        NULLIF(current_setting('app.current_user_id', true), '')::UUID,
        '00000000-0000-0000-0000-000000000000'::UUID
    );
END;
$$;
"""


def _replace_policies(predicate: str) -> None:
    for table, policy in _POLICIES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {policy} ON {table}")
        op.execute(
            f"CREATE POLICY {policy} ON {table} FOR ALL "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )


def upgrade() -> None:
    op.execute(_CURRENT_USER_ID_FN)
    _replace_policies(_LAB_ROUTING)


def downgrade() -> None:
    _replace_policies(_OPEN_0073)
    op.execute(_0117_CURRENT_USER_ID_FN)
