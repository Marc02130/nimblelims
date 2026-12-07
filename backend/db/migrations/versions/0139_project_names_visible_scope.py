"""Project names are unique only among projects the caller can read.

Revision ID: 0139_project_names_visible_scope
Revises: 0138_client_scoped_names

0138 made ``projects.name`` unique per ``client_id``. ``projects_access``
does not show every project at a client: lab staff outside the system client
see a project only through ``project_users``. A save onto a name held by an
unassigned project at the same client failed on ``uq_projects_name_client``,
and a free name succeeded, so the conflict confirmed the hidden name.

The unique index is replaced by a plain index on the same columns. The
projects router checks the name among rows ``projects_access`` returns, under
a transaction advisory lock on (client, name), so two writers that can see
each other's rows still cannot save the same name.

Downgrade restores the unique index. It fails if one client now holds two
projects with the same name; those rows have to be renamed by hand first.
"""
from __future__ import annotations

from alembic import op

revision = "0139_project_names_visible_scope"
down_revision = "0138_client_scoped_names"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_projects_name_client ON projects (name, client_id)"
    )
    op.execute("DROP INDEX IF EXISTS uq_projects_name_client")


def downgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX uq_projects_name_client ON projects (name, client_id)"
    )
    op.execute("DROP INDEX IF EXISTS idx_projects_name_client")
