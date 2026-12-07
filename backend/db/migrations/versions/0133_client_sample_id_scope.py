"""Scope samples.client_sample_id uniqueness to the project.

Revision ID: 0133_client_sample_id_scope
Revises: 0132_run_checklist_client_scope

0010 made client_sample_id unique for the whole lab. Row-level security hides
other clients' samples, so a receive that reused another client's sponsor id
failed on that index and confirmed the id exists. The id now has to be unique
only within the project the sample belongs to. Receiving into a project
requires access to it, so every row the index can collide with is a row the
caller can already see.

The schema catalog reflected the old single-column index as is_unique on
samples.client_sample_id; that flag is cleared.

Downgrade recreates the lab-wide index. It fails if two projects now hold the
same client_sample_id; those rows have to be resolved by hand first.
"""
from alembic import op
import sqlalchemy as sa

revision = "0133_client_sample_id_scope"
down_revision = "0132_run_checklist_client_scope"
branch_labels = None
depends_on = None

OLD_INDEX = "idx_samples_client_sample_id"
NEW_INDEX = "idx_samples_project_client_sample_id"
NO_USER = "00000000-0000-0000-0000-000000000000"


def _set_catalog_unique(flag: bool) -> None:
    """schema_columns has FORCE RLS; act as an Administrator as 0089 does."""
    conn = op.get_bind()
    admin = conn.execute(
        sa.text(
            """
            SELECT u.id FROM users u JOIN roles r ON r.id = u.role_id
            WHERE r.name = 'Administrator'
            ORDER BY (u.id = '00000000-0000-0000-0000-000000000001') DESC, u.created_at
            LIMIT 1
            """
        )
    ).scalar()
    if admin is not None:
        conn.execute(
            sa.text("SELECT set_config('app.current_user_id', :v, false)"),
            {"v": str(admin)},
        )
    conn.execute(
        sa.text(
            """
            UPDATE schema_columns
            SET is_unique = :flag, modified_at = NOW()
            WHERE physical_name = 'client_sample_id'
              AND table_id IN (
                  SELECT id FROM schema_tables WHERE physical_name = 'samples'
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
    op.create_index(
        NEW_INDEX,
        "samples",
        ["project_id", "client_sample_id"],
        unique=True,
    )
    op.drop_index(OLD_INDEX, table_name="samples")
    _set_catalog_unique(False)


def downgrade() -> None:
    op.create_index(OLD_INDEX, "samples", ["client_sample_id"], unique=True)
    op.drop_index(NEW_INDEX, table_name="samples")
    _set_catalog_unique(True)
