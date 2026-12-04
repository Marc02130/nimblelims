"""Scope lims_runs.name uniqueness to the creator's client.

Revision ID: 0135_lims_run_name_client_scope
Revises: 0134_routing_read_policies

0049 added uq_lims_runs_name, unique for the whole database. lims_runs_access
shows a run only to users in the same client as its creator, so a create or
rename that reused another client's run name hit that constraint and told the
caller the name exists. It also reserved the name for every other client.

A run name now has to be unique only among runs whose creator is in the same
client. That is the lims_runs_access boundary, and it follows the creator's
current client the same way the policy does. A unique index cannot express a
join to users, so a trigger enforces it. The trigger takes a transaction
advisory lock on (client, name) before it looks, so two concurrent writes of
the same name in one client run one after the other and the second sees the
first. The trigger runs as the writer, under the writer's row-level security,
so it can only match a row the writer can already read. That is every row it
needs: lims_runs_access only lets a non-admin write a run whose creator is in
their own client, and an administrator reads every run.

The violation is SQLSTATE 23505 with constraint uq_lims_runs_client_name, so
callers handle it as any other unique violation.

The schema catalog reflected uq_lims_runs_name as is_unique on lims_runs.name;
that flag is cleared.

Downgrade recreates the database-wide constraint. It fails if two clients now
hold the same run name; those rows have to be resolved by hand first.
"""
from alembic import op
import sqlalchemy as sa

revision = "0135_lims_run_name_client_scope"
down_revision = "0134_routing_read_policies"
branch_labels = None
depends_on = None

OLD_CONSTRAINT = "uq_lims_runs_name"
NEW_CONSTRAINT = "uq_lims_runs_client_name"
NO_USER = "00000000-0000-0000-0000-000000000000"

_NAME_FN = f"""
CREATE OR REPLACE FUNCTION public.refuse_duplicate_lims_run_name()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog, public
AS $$
DECLARE
    owner_client UUID;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.name IS NOT DISTINCT FROM OLD.name
       AND NEW.created_by IS NOT DISTINCT FROM OLD.created_by THEN
        RETURN NEW;
    END IF;
    IF NEW.created_by IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT u.client_id INTO owner_client
      FROM public.users u
     WHERE u.id = NEW.created_by;
    IF owner_client IS NULL THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(
        hashtextextended('lims_runs.name:' || owner_client::text || ':' || NEW.name, 0)
    );
    IF EXISTS (
        SELECT 1
          FROM public.lims_runs r
          JOIN public.users u ON u.id = r.created_by
         WHERE r.name = NEW.name
           AND u.client_id = owner_client
           AND r.id IS DISTINCT FROM NEW.id
    ) THEN
        RAISE EXCEPTION 'LIMS run name already exists for this client'
            USING ERRCODE = '23505', CONSTRAINT = '{NEW_CONSTRAINT}';
    END IF;
    RETURN NEW;
END;
$$;
"""


def _set_catalog_unique(flag: bool) -> None:
    """schema_columns has FORCE RLS; act as an Administrator as 0133 does."""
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
                  SELECT id FROM schema_tables WHERE physical_name = 'lims_runs'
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
    op.execute(_NAME_FN)
    op.execute(
        "DROP TRIGGER IF EXISTS lims_runs_refuse_duplicate_name ON lims_runs"
    )
    op.execute(
        "CREATE TRIGGER lims_runs_refuse_duplicate_name "
        "BEFORE INSERT OR UPDATE OF name, created_by ON lims_runs "
        "FOR EACH ROW EXECUTE FUNCTION public.refuse_duplicate_lims_run_name()"
    )
    op.execute(f"ALTER TABLE lims_runs DROP CONSTRAINT IF EXISTS {OLD_CONSTRAINT}")
    _set_catalog_unique(False)


def downgrade() -> None:
    op.execute(
        f"ALTER TABLE lims_runs ADD CONSTRAINT {OLD_CONSTRAINT} UNIQUE (name)"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS lims_runs_refuse_duplicate_name ON lims_runs"
    )
    op.execute("DROP FUNCTION IF EXISTS public.refuse_duplicate_lims_run_name()")
    _set_catalog_unique(True)
