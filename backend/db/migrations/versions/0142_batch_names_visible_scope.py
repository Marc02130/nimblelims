"""Batch names are unique only among batches the caller can read.

Revision ID: 0142_batch_names_visible_scope
Revises: 0141_step_types_catalog_write

``batches.name`` was unique for the whole database (``batches_name_key`` and
``idx_batches_name_unique``). ``batches_access`` returns a batch only when the
caller can reach a sample inside it. A rename onto a name held by a batch the
policy hides failed on the unique index, and a free name succeeded, so the
conflict confirmed the hidden name and reserved it across clients.

The unique constraint and index are replaced by a plain index on ``name``.
The batches router checks the name among rows ``batches_access`` returns,
under a transaction advisory lock on the name, so two writers that can see
each other's rows still cannot save the same name.

Downgrade restores the unique constraint and index. It fails if two batches
now share a name; those rows have to be renamed by hand first.
"""
from __future__ import annotations

import importlib.util
import os

import sqlalchemy as sa
from alembic import op

revision = "0142_batch_names_visible_scope"
down_revision = "0141_step_types_catalog_write"
branch_labels = None
depends_on = None

NO_USER = "00000000-0000-0000-0000-000000000000"


def _m0089():
    path = os.path.join(os.path.dirname(__file__), "0089_register_schema_catalog.py")
    spec = importlib.util.spec_from_file_location("_m0089_for_0142", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _set_name_unique(conn, flag: bool) -> None:
    m = _m0089()
    m._bind_admin(conn)
    conn.execute(
        sa.text(
            """
            UPDATE schema_columns
            SET is_unique = :flag, modified_at = NOW()
            WHERE physical_name = 'name'
              AND table_id IN (
                  SELECT id FROM schema_tables WHERE physical_name = 'batches'
              )
            """
        ),
        {"flag": flag},
    )
    conn.execute(
        sa.text("SELECT set_config('app.current_user_id', :v, false)"),
        {"v": NO_USER},
    )


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS idx_batches_name ON batches (name)")
    op.execute("ALTER TABLE batches DROP CONSTRAINT IF EXISTS batches_name_key")
    op.execute("DROP INDEX IF EXISTS batches_name_key")
    op.execute("DROP INDEX IF EXISTS idx_batches_name_unique")
    _set_name_unique(op.get_bind(), False)


def downgrade() -> None:
    _set_name_unique(op.get_bind(), True)
    op.create_unique_constraint("batches_name_key", "batches", ["name"])
    op.create_index("idx_batches_name_unique", "batches", ["name"], unique=True)
    op.execute("DROP INDEX IF EXISTS idx_batches_name")
