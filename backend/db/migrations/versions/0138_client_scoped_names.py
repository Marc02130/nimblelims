"""Scope record names to the boundary row-level security already enforces.

Revision ID: 0138_client_scoped_names
Revises: 0137_agent_settings_per_client

``name`` was unique for the whole database on experiment templates,
experiments, LIMS runs, ELN processes, client projects, projects, samples,
and tests. Row-level security hides other clients' rows, so a save that
reused another client's name failed on that index. The failure confirmed the
name exists, and the first client to save a name kept everyone else from
using it.

Each name is now unique only inside the scope its policy grants:

- experiment_templates, experiments, lims_runs, eln_processes: the owning
  client. These tables had no client column; their policies matched
  ``created_by`` against the caller's client. ``client_id`` is added and
  stamped from the creator by a BEFORE INSERT trigger and never changes after
  that. The policies now compare that column, so the rows a caller can read
  and the rows the index compares against are the same set. Unowned rows
  (no creator) share one NULL scope and stay unique among themselves.
- client_projects, projects: ``client_id``.
- samples: ``project_id``. Saving a sample needs access to the project, so
  every row the index can collide with is one the caller can already read.
- tests: ``sample_id``. Test names are built from the sample name, so they
  follow the sample.

The schema catalog flags ``name`` as no longer unique on these tables and
registers the new ``client_id`` column for clients that catalog the table.

Downgrade restores the database-wide indexes and the ``created_by`` policies.
It fails if two scopes now hold the same name; those rows have to be renamed
by hand first.
"""
from __future__ import annotations

import importlib.util
import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0138_client_scoped_names"
down_revision = "0137_agent_settings_per_client"
branch_labels = None
depends_on = None

NO_USER = "00000000-0000-0000-0000-000000000000"
STAMP_FUNCTION = "stamp_owner_client_id"

OWNED = ("experiment_templates", "experiments", "lims_runs", "eln_processes")

# table -> (scope column, new index, old unique constraint, old extra unique index)
SCOPES = {
    "experiment_templates": (
        "client_id",
        "uq_experiment_templates_name_client",
        "uq_experiment_templates_name",
        None,
    ),
    "experiments": ("client_id", "uq_experiments_name_client", "uq_experiments_name", None),
    "lims_runs": ("client_id", "uq_lims_runs_name_client", "uq_lims_runs_name", None),
    "eln_processes": ("client_id", "uq_eln_processes_name_client", "uq_eln_processes_name", None),
    "client_projects": (
        "client_id",
        "uq_client_projects_name_client",
        "client_projects_name_key",
        None,
    ),
    "projects": ("client_id", "uq_projects_name_client", "projects_name_key", "idx_projects_name_unique"),
    "samples": ("project_id", "uq_samples_name_project", "samples_name_key", "idx_samples_name_unique"),
    "tests": ("sample_id", "uq_tests_name_sample", "tests_name_key", None),
}

OWNED_POLICY = """\
    is_admin() OR (
        has_experiment_access() AND
        client_id = (
            SELECT u.client_id FROM users u
            WHERE u.id = current_user_id()
        )
    )\
"""

# Policy from 0042 (and 0047 / 0049 for eln_processes / lims_runs).
CREATOR_POLICY = """\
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


def _m0089():
    path = os.path.join(os.path.dirname(__file__), "0089_register_schema_catalog.py")
    spec = importlib.util.spec_from_file_location("_m0089_for_0135", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _release_admin(conn) -> None:
    conn.execute(
        sa.text("SELECT set_config('app.current_user_id', :v, false)"),
        {"v": NO_USER},
    )


def _set_name_unique(conn, flag: bool) -> None:
    conn.execute(
        sa.text(
            """
            UPDATE schema_columns
            SET is_unique = :flag, modified_at = NOW()
            WHERE physical_name = 'name'
              AND table_id IN (
                  SELECT id FROM schema_tables WHERE physical_name = ANY(:tables)
              )
            """
        ),
        {"flag": flag, "tables": list(SCOPES)},
    )


def _catalog_client_column(conn, m, admin) -> None:
    """Register client_id for clients that already catalog the owned table."""
    reflected = m._reflect(conn, list(OWNED))
    for table in OWNED:
        col = {c["name"]: c for c in reflected.get(table, [])}.get("client_id")
        if col is None:
            continue
        rows = conn.execute(
            sa.text("SELECT client_id, id FROM schema_tables WHERE physical_name = :p"),
            {"p": table},
        ).all()
        for client, table_id in rows:
            have = conn.execute(
                sa.text(
                    "SELECT 1 FROM schema_columns WHERE table_id = :t AND physical_name = 'client_id'"
                ),
                {"t": table_id},
            ).scalar()
            if have:
                continue
            conn.execute(
                sa.text(
                    """
                    INSERT INTO schema_columns (id, client_id, table_id, display_name, physical_name, data_type,
                        nullable, sort_order, status, is_platform, is_identity, is_fk, fk_table, is_unique,
                        pg_type, origin, active, created_at, created_by, modified_at, modified_by)
                    VALUES (:id, :c, :t, :d, 'client_id', :dt, :n, :o, 'active', true, false, :fk, :fkt, false,
                        :pg, 'reflected', true, NOW(), :u, NOW(), :u)
                    """
                ),
                {
                    "id": m._id(client, table, "col", "client_id"),
                    "c": client,
                    "t": table_id,
                    "d": m._column_display("client_id", col["is_fk"]),
                    "dt": m._map_type(col["udt"], col["is_fk"], col["fk_table"]),
                    "n": col["nullable"],
                    "o": col["ordinal"],
                    "fk": col["is_fk"],
                    "fkt": col["fk_table"],
                    "pg": col["udt"],
                    "u": admin,
                },
            )


def _uncatalog_client_column(conn, m) -> None:
    clients = [row[0] for row in conn.execute(sa.text("SELECT id FROM clients")).all()]
    col_ids = [m._id(client, table, "col", "client_id") for client in clients for table in OWNED]
    if not col_ids:
        return
    for table in ("schema_layout_fields", "schema_privileges"):
        conn.execute(
            sa.text(f"DELETE FROM {table} WHERE column_id = ANY(CAST(:c AS uuid[]))"),
            {"c": col_ids},
        )
    conn.execute(
        sa.text("DELETE FROM schema_columns WHERE id = ANY(CAST(:c AS uuid[]))"),
        {"c": col_ids},
    )


def upgrade() -> None:
    conn = op.get_bind()
    m = _m0089()
    admin = m._bind_admin(conn)

    for table in OWNED:
        op.add_column(
            table,
            sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            f"fk_{table}_client_id_clients",
            table,
            "clients",
            ["client_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        # FORCE RLS applies to the migration role too; the bound Administrator
        # sees every row, so every row is stamped. User triggers are off so
        # the backfill does not rewrite modified_at.
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER USER")
        op.execute(
            f"""
            UPDATE {table} t SET client_id = u.client_id
            FROM users u WHERE u.id = t.created_by
            """
        )
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER USER")
        op.create_index(f"idx_{table}_client_id", table, ["client_id"])

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION public.{STAMP_FUNCTION}()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                NEW.client_id := (
                    SELECT u.client_id FROM public.users u WHERE u.id = NEW.created_by
                );
            ELSE
                NEW.client_id := OLD.client_id;
            END IF;
            RETURN NEW;
        END;
        $$;
        """
    )
    for table in OWNED:
        op.execute(
            f"CREATE TRIGGER {table}_stamp_client_id "
            f"BEFORE INSERT OR UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION public.{STAMP_FUNCTION}()"
        )
        op.execute(f"DROP POLICY IF EXISTS {table}_access ON {table}")
        op.execute(f"CREATE POLICY {table}_access ON {table} FOR ALL USING ({OWNED_POLICY})")

    for table, (scope, new_index, old_constraint, old_index) in SCOPES.items():
        nulls = " NULLS NOT DISTINCT" if table in OWNED else ""
        op.execute(f"CREATE UNIQUE INDEX {new_index} ON {table} (name, {scope}){nulls}")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {old_constraint}")
        op.execute(f"DROP INDEX IF EXISTS {old_constraint}")
        if old_index:
            op.execute(f"DROP INDEX IF EXISTS {old_index}")

    _set_name_unique(conn, False)
    _catalog_client_column(conn, m, admin)
    _release_admin(conn)


def downgrade() -> None:
    conn = op.get_bind()
    m = _m0089()
    m._bind_admin(conn)
    _uncatalog_client_column(conn, m)
    _set_name_unique(conn, True)
    _release_admin(conn)

    for table, (_scope, new_index, old_constraint, old_index) in SCOPES.items():
        op.create_unique_constraint(old_constraint, table, ["name"])
        if old_index:
            op.create_index(old_index, table, ["name"], unique=True)
        op.drop_index(new_index, table_name=table)

    for table in OWNED:
        op.execute(f"DROP POLICY IF EXISTS {table}_access ON {table}")
        op.execute(f"CREATE POLICY {table}_access ON {table} FOR ALL USING ({CREATOR_POLICY})")
        op.execute(f"DROP TRIGGER IF EXISTS {table}_stamp_client_id ON {table}")
        op.drop_index(f"idx_{table}_client_id", table_name=table)
        op.drop_constraint(f"fk_{table}_client_id_clients", table, type_="foreignkey")
        op.drop_column(table, "client_id")
    op.execute(f"DROP FUNCTION IF EXISTS public.{STAMP_FUNCTION}()")
