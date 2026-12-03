"""Step accepted-sample-type policies: replace the signed-in-only RLS.

Revision ID: 0124_step_types_policies
Revises: 0123_login_throttle_by_source

0073 gave eln_process_definition_step_accepted_sample_types one
``FOR ALL USING (is_admin() OR current_user_id() IS NOT NULL)`` policy.
current_user_id() never returns NULL (an unset setting is the zero UUID),
so every lims_app session, including a Client, could read and write the
step allow-lists.

* SELECT: lab roles (has_experiment_access) or config:edit. Routing-map
  saves (config:edit) read the first-step lists to check handoffs.
* INSERT / UPDATE / DELETE: lab roles only. Matches the experiment:manage
  gate on ``PUT .../accepted-sample-types``.

Nothing is rewritten or deleted. Downgrade restores the 0073 policy.
"""

from __future__ import annotations

from alembic import op

revision = "0124_step_types_policies"
down_revision = "0123_login_throttle_by_source"
branch_labels = None
depends_on = None

_TABLE = "eln_process_definition_step_accepted_sample_types"
_OLD_POLICY = "step_accepted_sample_types_access"
_PREFIX = "step_accepted_sample_types"
_READ = "is_admin() OR has_experiment_access() OR has_config_edit()"
_WRITE = "is_admin() OR has_experiment_access()"


def upgrade() -> None:
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS {_OLD_POLICY} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_PREFIX}_select ON {_TABLE} FOR SELECT "
        f"USING ({_READ})"
    )
    op.execute(
        f"CREATE POLICY {_PREFIX}_insert ON {_TABLE} FOR INSERT "
        f"WITH CHECK ({_WRITE})"
    )
    op.execute(
        f"CREATE POLICY {_PREFIX}_update ON {_TABLE} FOR UPDATE "
        f"USING ({_WRITE}) WITH CHECK ({_WRITE})"
    )
    op.execute(
        f"CREATE POLICY {_PREFIX}_delete ON {_TABLE} FOR DELETE "
        f"USING ({_WRITE})"
    )


def downgrade() -> None:
    for command in ("select", "insert", "update", "delete"):
        op.execute(f"DROP POLICY IF EXISTS {_PREFIX}_{command} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_OLD_POLICY} ON {_TABLE} FOR ALL "
        "USING (is_admin() OR current_user_id() IS NOT NULL) "
        "WITH CHECK (is_admin() OR current_user_id() IS NOT NULL)"
    )
