"""Parser read policies: replace the always-true RLS on parser tables.

Revision ID: 0122_parser_read_policies
Revises: 0121_shared_reason_rules

0055 gave data_parsers, parser_analyses and parser_setup_files one
``FOR ALL USING (is_admin() OR true)`` policy, so any user connected as
lims_app (including a Client) could read parser configs, analysis links
and setup-file contents.

* data_parsers / parser_analyses: SELECT for lab roles that import runs
  (has_experiment_access) or edit config (has_config_edit). Writes need
  config:edit. Matches ``require_parser_read`` / ``require_config_edit``.
* parser_setup_files: every command needs config:edit.

Nothing is rewritten or deleted. Downgrade restores the 0055 policies.
"""

from __future__ import annotations

from alembic import op

revision = "0122_parser_read_policies"
down_revision = "0121_shared_reason_rules"
branch_labels = None
depends_on = None

_CONFIG_EDIT = "is_admin() OR has_config_edit()"
_PARSER_READ = "is_admin() OR has_experiment_access() OR has_config_edit()"

_TABLES = (
    ("data_parsers", _PARSER_READ),
    ("parser_analyses", _PARSER_READ),
    ("parser_setup_files", _CONFIG_EDIT),
)


def upgrade() -> None:
    for table, read_policy in _TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {table}_access ON {table}")
        op.execute(
            f"CREATE POLICY {table}_select ON {table} FOR SELECT "
            f"USING ({read_policy})"
        )
        op.execute(
            f"CREATE POLICY {table}_insert ON {table} FOR INSERT "
            f"WITH CHECK ({_CONFIG_EDIT})"
        )
        op.execute(
            f"CREATE POLICY {table}_update ON {table} FOR UPDATE "
            f"USING ({_CONFIG_EDIT}) WITH CHECK ({_CONFIG_EDIT})"
        )
        op.execute(
            f"CREATE POLICY {table}_delete ON {table} FOR DELETE "
            f"USING ({_CONFIG_EDIT})"
        )


def downgrade() -> None:
    for table, _read_policy in _TABLES:
        for command in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS {table}_{command} ON {table}")
        op.execute(
            f"CREATE POLICY {table}_access ON {table} FOR ALL "
            "USING (is_admin() OR true)"
        )
