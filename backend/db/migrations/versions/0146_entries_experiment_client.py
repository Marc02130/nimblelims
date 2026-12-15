"""Notebook entries follow the parent experiment's stamped client.

Revision ID: 0146_entries_experiment_client
Revises: 0145_container_names_visible

0138 stamps ``experiments.client_id`` from the creator and never changes it.
The ``entries``, ``entry_field_values`` and ``entry_field_definitions``
policies from 0048 still matched the entry creator's *current* client. After
an administrator moved that account to another client, the creator (and
anyone in the new client given the entry id) could read and change the entry
and its stored values, while staff on the experiment's client lost it.

Each policy now grants a row only when the parent experiment's stamped
``client_id`` is the caller's client, the same rule the experiments policy
applies. ``FOR ALL USING`` also serves as the insert/update check, so an
entry or value cannot be written under an experiment the caller cannot see.

No rows are changed. Downgrade restores the 0048 policies.
"""

from __future__ import annotations

from alembic import op

revision = "0146_entries_experiment_client"
down_revision = "0145_container_names_visible"
branch_labels = None
depends_on = None


_VISIBLE_EXPERIMENTS = """\
SELECT x.id FROM experiments x
            WHERE x.client_id = (
                SELECT u.client_id FROM users u
                WHERE u.id = current_user_id()
            )\
"""

_ENTRY_POLICY = f"""\
    is_admin() OR (
        has_experiment_access() AND
        experiment_id IN (
            {_VISIBLE_EXPERIMENTS}
        )
    )\
"""

_ENTRY_CHILD_POLICY = f"""\
    is_admin() OR (
        has_experiment_access() AND
        entry_id IN (
            SELECT e.id FROM entries e
            WHERE e.experiment_id IN (
                {_VISIBLE_EXPERIMENTS}
            )
        )
    )\
"""

# 0048 definitions, restored on downgrade.
_OLD_CREATOR_POLICY = """\
    is_admin() OR (
        has_experiment_access() AND
        created_by IN (
            SELECT u.id FROM users u
            WHERE u.client_id = (
                SELECT u2.client_id FROM users u2
                WHERE u2.id = current_user_id()
            )
        )
    )\
"""

_OLD_ENTRY_CHILD_POLICY = """\
    is_admin() OR (
        has_experiment_access() AND
        entry_id IN (
            SELECT e.id FROM entries e
            WHERE e.created_by IN (
                SELECT u.id FROM users u
                WHERE u.client_id = (
                    SELECT u2.client_id FROM users u2
                    WHERE u2.id = current_user_id()
                )
            )
        )
    )\
"""


def _replace(table: str, policy: str) -> None:
    op.execute(f"DROP POLICY IF EXISTS {table}_access ON {table};")
    op.execute(f"CREATE POLICY {table}_access ON {table} FOR ALL USING ({policy});")


def upgrade() -> None:
    _replace("entries", _ENTRY_POLICY)
    _replace("entry_field_values", _ENTRY_CHILD_POLICY)
    _replace("entry_field_definitions", _ENTRY_CHILD_POLICY)


def downgrade() -> None:
    _replace("entry_field_definitions", _OLD_ENTRY_CHILD_POLICY)
    _replace("entry_field_values", _OLD_CREATOR_POLICY)
    _replace("entries", _OLD_CREATOR_POLICY)
