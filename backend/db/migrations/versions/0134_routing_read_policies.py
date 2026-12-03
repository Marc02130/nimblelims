"""Routing map read policy, and a null current_user_id() when unset.

Revision ID: 0134_routing_read_policies
Revises: 0133_client_sample_id_scope

0073 gave routing_map one ``FOR ALL USING (is_admin() OR current_user_id()
IS NOT NULL)`` policy. current_user_id() substituted a nil id when
app.current_user_id was blank or unset, so the clause was always true and
any session connected as lims_app (including a Client, or one with no user)
could read and write every routing row.

* routing_map: every command needs a lab role that runs work
  (has_experiment_access) or edits config (has_config_edit). Matches
  ``require_routing_read`` on ``GET /v1/routing-map``. Writes stay app-gated
  by config:edit.
* current_user_id() returns NULL when the setting is blank or unset, so an
  empty setting no longer counts as a user in any policy.

Step accepted-sample-type policies are not touched. ``0124_step_types_policies``
already replaced that table's open 0073 policy: SELECT is lab roles or
config:edit, and writes are lab roles only. Recreating a FOR ALL policy here
would OR with those policies and let config:edit write.

Nothing is rewritten or deleted. Downgrade restores the 0073 routing_map
policy and the 0117 current_user_id().
"""

from __future__ import annotations

from alembic import op

revision = "0134_routing_read_policies"
down_revision = "0133_client_sample_id_scope"
branch_labels = None
depends_on = None

_TABLE = "routing_map"
_POLICY = "routing_map_access"
_LAB_ROUTING = "is_admin() OR has_experiment_access() OR has_config_edit()"
_OPEN_0073 = "is_admin() OR current_user_id() IS NOT NULL"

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


def _replace_routing_policy(predicate: str) -> None:
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {_POLICY} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_POLICY} ON {_TABLE} FOR ALL "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )


def upgrade() -> None:
    op.execute(_CURRENT_USER_ID_FN)
    _replace_routing_policy(_LAB_ROUTING)


def downgrade() -> None:
    _replace_routing_policy(_OPEN_0073)
    op.execute(_0117_CURRENT_USER_ID_FN)
