"""Scope samples.name uniqueness to the project.

Revision ID: 0135_sample_name_project_scope
Revises: 0134_routing_read_policies

0001 made samples.name unique for the whole lab (samples_name_key), and 0005
added a second lab-wide unique index (idx_samples_name_unique). Row-level
security hides other clients' samples, so a create, accession, or rename that
reused another client's sample name failed on those indexes and confirmed the
name exists; saving a free name first also stopped the other client from
using it. The name now has to be unique only within the project the sample
belongs to. samples_access checks has_project_access(project_id) for every
command, so every row the new index can collide with is a row the caller can
already see.

A plain index on name is kept for lookups by name across projects (scan
resolve, import linking).

The schema catalog reflected the old single-column constraint as is_unique on
samples.name; that flag is cleared.

Downgrade recreates the lab-wide constraint and index. It fails if two
projects now hold the same sample name; those rows have to be resolved by hand
first.
"""
from alembic import op
import sqlalchemy as sa

revision = "0135_sample_name_project_scope"
down_revision = "0134_routing_read_policies"
branch_labels = None
depends_on = None

OLD_CONSTRAINT = "samples_name_key"
OLD_INDEX = "idx_samples_name_unique"
NEW_INDEX = "idx_samples_project_name"
LOOKUP_INDEX = "idx_samples_name"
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
            WHERE physical_name = 'name'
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
    op.create_index(NEW_INDEX, "samples", ["project_id", "name"], unique=True)
    op.create_index(LOOKUP_INDEX, "samples", ["name"])
    op.drop_index(OLD_INDEX, table_name="samples")
    op.drop_constraint(OLD_CONSTRAINT, "samples", type_="unique")
    _set_catalog_unique(False)


def downgrade() -> None:
    op.create_unique_constraint(OLD_CONSTRAINT, "samples", ["name"])
    op.create_index(OLD_INDEX, "samples", ["name"], unique=True)
    op.drop_index(LOOKUP_INDEX, table_name="samples")
    op.drop_index(NEW_INDEX, table_name="samples")
    _set_catalog_unique(True)
