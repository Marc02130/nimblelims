"""Scope container names to the owning client.

Revision ID: 0143_container_names_client
Revises: 0142_batch_names_visible_scope

``containers.name`` was unique for the whole database (``containers_name_key``
from 0001 and ``idx_containers_name_unique`` from 0005). Row-level security
hides other clients' containers, so a create or rename that reused another
client's name failed on that index. The failure confirmed the hidden name
exists, and the first client to save a name kept everyone else from using it.

``client_id`` is added and stamped from the creator by the same BEFORE INSERT
OR UPDATE trigger 0138 installed for experiments (``stamp_owner_client_id``);
it never changes after insert. The name is now unique per ``client_id``.
Containers with no creator share one NULL scope and stay unique among
themselves. The container policies are unchanged.

The schema catalog flags ``name`` as no longer unique on containers and
registers the new ``client_id`` column for clients that catalog the table.

Downgrade restores the database-wide constraint and index. It fails if two clients now
hold the same container name; those rows have to be renamed by hand first.
"""
from __future__ import annotations

import importlib.util
import os

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0143_container_names_client"
down_revision = "0142_batch_names_visible_scope"
branch_labels = None
depends_on = None

NO_USER = "00000000-0000-0000-0000-000000000000"
STAMP_FUNCTION = "stamp_owner_client_id"
TABLE = "containers"
NEW_INDEX = "uq_containers_name_client"
OLD_CONSTRAINT = "containers_name_key"
OLD_INDEX = "idx_containers_name_unique"


def _m0089():
    path = os.path.join(os.path.dirname(__file__), "0089_register_schema_catalog.py")
    spec = importlib.util.spec_from_file_location("_m0089_for_0143", path)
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
                  SELECT id FROM schema_tables WHERE physical_name = :t
              )
            """
        ),
        {"flag": flag, "t": TABLE},
    )


def _catalog_client_column(conn, m, admin) -> None:
    """Register client_id for clients that already catalog containers."""
    reflected = m._reflect(conn, [TABLE])
    col = {c["name"]: c for c in reflected.get(TABLE, [])}.get("client_id")
    if col is None:
        return
    rows = conn.execute(
        sa.text("SELECT client_id, id FROM schema_tables WHERE physical_name = :p"),
        {"p": TABLE},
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
                "id": m._id(client, TABLE, "col", "client_id"),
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
    col_ids = [m._id(client, TABLE, "col", "client_id") for client in clients]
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

    op.add_column(
        TABLE,
        sa.Column("client_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        f"fk_{TABLE}_client_id_clients",
        TABLE,
        "clients",
        ["client_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # FORCE RLS applies to the migration role too; the bound Administrator
    # sees every row, so every row is stamped. User triggers are off so the
    # backfill does not rewrite modified_at.
    op.execute(f"ALTER TABLE {TABLE} DISABLE TRIGGER USER")
    op.execute(
        f"""
        UPDATE {TABLE} t SET client_id = u.client_id
        FROM users u WHERE u.id = t.created_by
        """
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE TRIGGER USER")
    op.create_index(f"idx_{TABLE}_client_id", TABLE, ["client_id"])

    op.execute(
        f"CREATE TRIGGER {TABLE}_stamp_client_id "
        f"BEFORE INSERT OR UPDATE ON {TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION public.{STAMP_FUNCTION}()"
    )

    op.execute(
        f"CREATE UNIQUE INDEX {NEW_INDEX} ON {TABLE} (name, client_id) NULLS NOT DISTINCT"
    )
    op.execute(f"ALTER TABLE {TABLE} DROP CONSTRAINT IF EXISTS {OLD_CONSTRAINT}")
    op.execute(f"DROP INDEX IF EXISTS {OLD_CONSTRAINT}")
    op.execute(f"DROP INDEX IF EXISTS {OLD_INDEX}")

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

    op.create_unique_constraint(OLD_CONSTRAINT, TABLE, ["name"])
    op.create_index(OLD_INDEX, TABLE, ["name"], unique=True)
    op.drop_index(NEW_INDEX, table_name=TABLE)
    op.execute(f"DROP TRIGGER IF EXISTS {TABLE}_stamp_client_id ON {TABLE}")
    op.drop_index(f"idx_{TABLE}_client_id", table_name=TABLE)
    op.drop_constraint(f"fk_{TABLE}_client_id_clients", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "client_id")
