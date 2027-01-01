"""Container names are unique only among containers the caller can read.

Revision ID: 0145_container_names_visible
Revises: 0144_system_client_staff_role

0143 made ``containers.name`` unique per owning client
(``uq_containers_name_client``). ``containers_select`` is narrower than the
client: it returns a container only when the caller can access a sample inside
it, or when it is still empty and they created it. A create, rename, or
receive that reused a name held by another project at the same client failed
on that index, and a free name succeeded, so the conflict confirmed the hidden
name.

The unique index is replaced by a plain index on ``(name, client_id)``.
``app.services.container_names.taken_container_names`` checks the name among
rows ``containers_select`` returns, under a transaction advisory lock on the
name, so two writers that can see each other's rows still cannot save the
same name. This is the same approach 0142 took for batch names.

Downgrade restores the unique index. It fails if two containers of one client
now share a name; those rows have to be renamed by hand first.
"""
from __future__ import annotations

from alembic import op

revision = "0145_container_names_visible"
down_revision = "0144_system_client_staff_role"
branch_labels = None
depends_on = None

TABLE = "containers"
UNIQUE_INDEX = "uq_containers_name_client"
PLAIN_INDEX = "idx_containers_name_client"


def upgrade() -> None:
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {PLAIN_INDEX} ON {TABLE} (name, client_id)"
    )
    op.execute(f"DROP INDEX IF EXISTS {UNIQUE_INDEX}")


def downgrade() -> None:
    op.execute(
        f"CREATE UNIQUE INDEX {UNIQUE_INDEX} ON {TABLE} (name, client_id) NULLS NOT DISTINCT"
    )
    op.execute(f"DROP INDEX IF EXISTS {PLAIN_INDEX}")
