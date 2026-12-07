"""Process definition policies: split the lab-wide FOR ALL policy.

Revision ID: 0135_process_def_write_rls
Revises: 0134_routing_read_policies

0074 opened eln_process_definitions and eln_process_definition_steps to
every lab role with one ``FOR ALL`` policy, so the read grant for the lab
catalog was also a write grant. A Lab Technician on any client could rename,
deactivate or add steps to a definition someone else created, and the next
instance snapshot copied those steps.

* SELECT: unchanged from 0074 (lab roles, has_experiment_access).
* UPDATE / DELETE: catalog editors only (is_admin or config:edit). Matches
  the config:edit gate on PATCH and POST ``.../steps``.
* INSERT definition: catalog editors, or a lab role inserting a row whose
  created_by is itself (POST of a new definition, ad-hoc process snapshot).
* INSERT step: catalog editors, or a lab role inserting its own row into a
  definition it created. A step can never be added to someone else's row.

Nothing is rewritten or deleted. Downgrade restores the 0074 policy.
"""

from __future__ import annotations

from alembic import op

revision = "0135_process_def_write_rls"
down_revision = "0134_routing_read_policies"
branch_labels = None
depends_on = None

_DEFS = "eln_process_definitions"
_STEPS = "eln_process_definition_steps"

_READ = "is_admin() OR has_experiment_access()"
_EDIT = "is_admin() OR has_config_edit()"
_DEF_INSERT = (
    f"{_EDIT} OR ("
    "has_experiment_access() "
    f"AND {_DEFS}.created_by = current_user_id())"
)
_STEP_INSERT = (
    f"{_EDIT} OR ("
    "has_experiment_access() "
    f"AND {_STEPS}.created_by = current_user_id() "
    "AND EXISTS ("
    f"SELECT 1 FROM {_DEFS} d "
    f"WHERE d.id = {_STEPS}.process_definition_id "
    "AND d.created_by = current_user_id()))"
)

_TABLES = (
    (_DEFS, _DEF_INSERT),
    (_STEPS, _STEP_INSERT),
)

_CATALOG_POLICY_0074 = "is_admin() OR has_experiment_access()"


def upgrade() -> None:
    for table, insert_check in _TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {table}_access ON {table}")
        op.execute(
            f"CREATE POLICY {table}_select ON {table} FOR SELECT "
            f"USING ({_READ})"
        )
        op.execute(
            f"CREATE POLICY {table}_insert ON {table} FOR INSERT "
            f"WITH CHECK ({insert_check})"
        )
        op.execute(
            f"CREATE POLICY {table}_update ON {table} FOR UPDATE "
            f"USING ({_EDIT}) WITH CHECK ({_EDIT})"
        )
        op.execute(
            f"CREATE POLICY {table}_delete ON {table} FOR DELETE "
            f"USING ({_EDIT})"
        )


def downgrade() -> None:
    for table, _insert_check in _TABLES:
        for command in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS {table}_{command} ON {table}")
        op.execute(
            f"CREATE POLICY {table}_access ON {table} FOR ALL "
            f"USING ({_CATALOG_POLICY_0074}) "
            f"WITH CHECK ({_CATALOG_POLICY_0074})"
        )
