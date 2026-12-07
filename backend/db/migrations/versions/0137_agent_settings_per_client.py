"""Configuring-agent settings: one row per client, not one per deployment.

Revision ID: 0137_agent_settings_per_client
Revises: 0136_client_role_read_only

0083 stored one deployment-wide configuring_agent_settings row. Any
config:edit user could replace its provider key, and the next run or SOP
parse for any client sent that client's lab file with that key.

* client_id (NOT NULL, unique, references clients ON DELETE RESTRICT). The existing row goes
  to the client of the user who last saved it (modified_by, else
  created_by). A row no user saved is removed.
* The name is no longer unique; every client's row is "Configuring agent".
* RLS: config:edit and the row's client is the session user's client
  (replaces the config:edit-only policy from 0083).

Downgrade keeps one row, clears its key (it belonged to one client), and
restores the 0083 policy.
"""

from __future__ import annotations

from alembic import op

revision = "0137_agent_settings_per_client"
down_revision = "0136_client_role_read_only"
branch_labels = None
depends_on = None

_TABLE = "configuring_agent_settings"
_OLD_POLICY = "configuring_agent_settings_config_edit"
_POLICY = "configuring_agent_settings_own_client"
_LEGACY_ID = "c0a16ae0-0000-4000-8000-000000000001"

_CONFIG_EDIT = """
    EXISTS (
        SELECT 1 FROM users u
        JOIN role_permissions rp ON rp.role_id = u.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE u.id = current_user_id()
          AND p.name = 'config:edit'
          AND p.active = true
    )
"""

_OWN_CLIENT = """
    EXISTS (
        SELECT 1 FROM users u
        JOIN role_permissions rp ON rp.role_id = u.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE u.id = current_user_id()
          AND u.client_id = configuring_agent_settings.client_id
          AND p.name = 'config:edit'
          AND p.active = true
    )
"""


def upgrade() -> None:
    op.execute(
        f"ALTER TABLE {_TABLE} ADD COLUMN client_id uuid REFERENCES clients(id) ON DELETE RESTRICT"
    )
    op.execute(
        f"""
        UPDATE {_TABLE} s
           SET client_id = u.client_id
          FROM users u
         WHERE u.id = COALESCE(s.modified_by, s.created_by)
        """
    )
    op.execute(f"DELETE FROM {_TABLE} WHERE client_id IS NULL")
    op.execute(f"ALTER TABLE {_TABLE} ALTER COLUMN client_id SET NOT NULL")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS configuring_agent_settings_name_key")
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT configuring_agent_settings_client_uniq UNIQUE (client_id)"
    )
    op.execute(f"DROP POLICY IF EXISTS {_OLD_POLICY} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_POLICY} ON {_TABLE} FOR ALL "
        f"USING ({_OWN_CLIENT}) WITH CHECK ({_OWN_CLIENT})"
    )
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute(f"DROP POLICY IF EXISTS {_POLICY} ON {_TABLE}")
    op.execute(
        f"CREATE POLICY {_OLD_POLICY} ON {_TABLE} FOR ALL "
        f"USING ({_CONFIG_EDIT}) WITH CHECK ({_CONFIG_EDIT})"
    )
    op.execute(f"DELETE FROM {_TABLE} WHERE id <> '{_LEGACY_ID}'")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS configuring_agent_settings_client_uniq")
    op.execute(f"ALTER TABLE {_TABLE} DROP COLUMN IF EXISTS client_id")
    op.execute(
        f"""
        INSERT INTO {_TABLE} (id, name)
        SELECT '{_LEGACY_ID}', 'Configuring agent'
        WHERE NOT EXISTS (SELECT 1 FROM {_TABLE} WHERE id = '{_LEGACY_ID}')
        """
    )
    op.execute(f"UPDATE {_TABLE} SET key_ciphertext = NULL")
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT configuring_agent_settings_name_key UNIQUE (name)"
    )
