"""Step accepted-sample-type policies: writes are catalog edits.

Revision ID: 0141_step_types_catalog_write
Revises: 0140_inactive_role_access

0124 let every lab role (has_experiment_access) insert, update and delete
eln_process_definition_step_accepted_sample_types. The allow-list on the
first typed step drives routing_map rows, so a Lab Technician could change
which sample types a shared procedure accepts, and where samples route,
on a definition someone else created.

* SELECT: unchanged from 0124 (lab roles or config:edit).
* INSERT / UPDATE / DELETE: catalog editors only (is_admin or config:edit).
  Matches the config:edit check on ``PUT .../accepted-sample-types`` and the
  write policies on eln_process_definition_steps (0135).

Nothing is rewritten or deleted. Downgrade restores the 0124 write policies.
"""

from __future__ import annotations

from alembic import op

revision = "0141_step_types_catalog_write"
down_revision = "0140_inactive_role_access"
branch_labels = None
depends_on = None

_TABLE = "eln_process_definition_step_accepted_sample_types"
_PREFIX = "step_accepted_sample_types"
_EDIT = "is_admin() OR has_config_edit()"
_WRITE_0124 = "is_admin() OR has_experiment_access()"


def _create_write_policies(predicate: str) -> None:
    for command in ("insert", "update", "delete"):
        op.execute(f"DROP POLICY IF EXISTS {_PREFIX}_{command} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_PREFIX}_insert ON {_TABLE} FOR INSERT "
        f"WITH CHECK ({predicate})"
    )
    op.execute(
        f"CREATE POLICY {_PREFIX}_update ON {_TABLE} FOR UPDATE "
        f"USING ({predicate}) WITH CHECK ({predicate})"
    )
    op.execute(
        f"CREATE POLICY {_PREFIX}_delete ON {_TABLE} FOR DELETE "
        f"USING ({predicate})"
    )


def upgrade() -> None:
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    _create_write_policies(_EDIT)


def downgrade() -> None:
    _create_write_policies(_WRITE_0124)
