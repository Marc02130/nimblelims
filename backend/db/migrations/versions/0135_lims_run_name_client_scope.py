"""Scope lims_runs.name uniqueness to the run creator's client.

Revision ID: 0135_lims_run_name_client_scope
Revises: 0134_routing_read_policies

0049 made lims_runs.name unique for the whole lab (uq_lims_runs_name), while
lims_runs_access only shows a non-administrator the runs whose creator is in
the caller's client. A create or rename that reused another client's run name
failed on that constraint, which confirmed the name exists and reserved it for
every client.

The name now has to be unique only among runs whose creator belongs to the
same client as the run's creator. That is the lims_runs_access boundary, so
every row the check can collide with is a row the caller can already see.

The boundary is the creator's current client (users.client_id), not a copy
stored on the run, because that is what lims_runs_access reads. A unique index
cannot follow a join, so a BEFORE INSERT / UPDATE trigger enforces it:

* It takes a transaction-scoped advisory lock on (client, name) before it
  looks, so two concurrent writes of the same name in one client serialize and
  the second sees the first once it commits.
* It runs SECURITY DEFINER as the table owner (lims_migrate, BYPASSRLS), so it
  sees every same-client row whatever the caller's session settings are.
* A collision raises unique_violation (23505), which the API turns into the
  generic 409 that names no value.
* Runs with no creator have no client and are not checked; lims_runs_access
  hides them from every non-administrator.

The schema catalog reflected the old single-column unique index as is_unique
on lims_runs.name; that flag is cleared.

Downgrade restores the lab-wide constraint. It fails if two clients now hold
the same run name; those rows have to be resolved by hand first.
"""
from alembic import op
import sqlalchemy as sa

revision = "0135_lims_run_name_client_scope"
down_revision = "0134_routing_read_policies"
branch_labels = None
depends_on = None

OLD_CONSTRAINT = "uq_lims_runs_name"
CLIENT_SCOPE = "uq_lims_runs_client_name"
FUNCTION = "refuse_lims_run_name_in_client"
TRIGGER = "lims_runs_name_unique_in_client"
NO_USER = "00000000-0000-0000-0000-000000000000"

_NAME_IN_CLIENT_FN = f"""
CREATE OR REPLACE FUNCTION public.{FUNCTION}()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_client uuid;
BEGIN
    IF TG_OP = 'UPDATE'
       AND NEW.name IS NOT DISTINCT FROM OLD.name
       AND NEW.created_by IS NOT DISTINCT FROM OLD.created_by THEN
        RETURN NEW;
    END IF;
    IF NEW.created_by IS NULL THEN
        RETURN NEW;
    END IF;
    SELECT u.client_id INTO v_client
      FROM public.users u
     WHERE u.id = NEW.created_by;
    IF v_client IS NULL THEN
        RETURN NEW;
    END IF;
    PERFORM pg_advisory_xact_lock(
        hashtextextended('lims_runs.name:' || v_client::text || ':' || NEW.name, 0)
    );
    IF EXISTS (
        SELECT 1
          FROM public.lims_runs r
          JOIN public.users creator ON creator.id = r.created_by
         WHERE r.name = NEW.name
           AND r.id <> NEW.id
           AND creator.client_id = v_client
    ) THEN
        RAISE EXCEPTION 'lims_run_name_taken'
            USING ERRCODE = 'unique_violation',
                  CONSTRAINT = '{CLIENT_SCOPE}';
    END IF;
    RETURN NEW;
END;
$$;
"""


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
    op.execute(_NAME_IN_CLIENT_FN)
    op.execute(f"REVOKE EXECUTE ON FUNCTION public.{FUNCTION}() FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.{FUNCTION}() TO lims_app")
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON lims_runs")
    op.execute(
        f"CREATE TRIGGER {TRIGGER} "
        "BEFORE INSERT OR UPDATE OF name, created_by ON lims_runs "
        f"FOR EACH ROW EXECUTE FUNCTION public.{FUNCTION}()"
    )
    op.execute(f"ALTER TABLE lims_runs DROP CONSTRAINT IF EXISTS {OLD_CONSTRAINT}")
    _set_catalog_unique(False)


def downgrade() -> None:
    op.execute(
        f"ALTER TABLE lims_runs ADD CONSTRAINT {OLD_CONSTRAINT} UNIQUE (name)"
    )
    op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON lims_runs")
    op.execute(f"DROP FUNCTION IF EXISTS public.{FUNCTION}()")
    _set_catalog_unique(True)
