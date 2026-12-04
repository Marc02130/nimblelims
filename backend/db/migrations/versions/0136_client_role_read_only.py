"""Client role: read permissions only.

Revision ID: 0136_client_role_read_only
Revises: 0135_process_def_write_rls

0013 meant to give the Client role sample/test/result/project/batch read, but
test:read and project:read were never created, so it granted test:assign,
result:review, and project:manage in their place. 0032 later added
result:read without removing result:review.

* Create test:read and project:read.
* Every role that holds test:assign / project:manage also gets the matching
  read permission, so role assignment checks (a caller must hold every
  permission of the role it assigns) keep working for those callers.
* Client holds exactly sample:read, test:read, result:read, project:read, and
  batch:read. test:assign, result:review, and project:manage are removed.

Downgrade removes test:read and project:read. It does not give the write
permissions back to Client.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0136_client_role_read_only"
down_revision = "0135_process_def_write_rls"
branch_labels = None
depends_on = None

_NEW_READ_PERMISSIONS = (
    ("test:read", "Read tests"),
    ("project:read", "Read projects"),
)
_READ_FOR_WRITE = (
    ("test:assign", "test:read"),
    ("project:manage", "project:read"),
)
_CLIENT_READ = (
    "sample:read",
    "test:read",
    "result:read",
    "project:read",
    "batch:read",
)
_CLIENT_FORBIDDEN = ("test:assign", "result:review", "project:manage")


def upgrade() -> None:
    conn = op.get_bind()
    for name, description in _NEW_READ_PERMISSIONS:
        conn.execute(
            sa.text(
                """
                INSERT INTO permissions (id, name, description, active, created_at, modified_at)
                VALUES (gen_random_uuid(), :name, :description, true, NOW(), NOW())
                ON CONFLICT (name) DO NOTHING
                """
            ),
            {"name": name, "description": description},
        )

    for write_name, read_name in _READ_FOR_WRITE:
        conn.execute(
            sa.text(
                """
                INSERT INTO role_permissions (role_id, permission_id)
                SELECT rp.role_id, rd.id
                  FROM role_permissions rp
                  JOIN permissions wr ON wr.id = rp.permission_id
                  JOIN permissions rd ON rd.name = :read_name
                  JOIN roles r ON r.id = rp.role_id
                 WHERE wr.name = :write_name
                   AND r.name <> 'Client'
                ON CONFLICT (role_id, permission_id) DO NOTHING
                """
            ),
            {"write_name": write_name, "read_name": read_name},
        )

    conn.execute(
        sa.text(
            """
            DELETE FROM role_permissions rp
             USING roles r, permissions p
             WHERE rp.role_id = r.id
               AND rp.permission_id = p.id
               AND r.name = 'Client'
               AND p.name = ANY(:names)
            """
        ),
        {"names": list(_CLIENT_FORBIDDEN)},
    )
    conn.execute(
        sa.text(
            """
            INSERT INTO role_permissions (role_id, permission_id)
            SELECT r.id, p.id
              FROM roles r
              JOIN permissions p ON p.name = ANY(:names)
             WHERE r.name = 'Client'
            ON CONFLICT (role_id, permission_id) DO NOTHING
            """
        ),
        {"names": list(_CLIENT_READ)},
    )


def downgrade() -> None:
    conn = op.get_bind()
    names = [name for name, _ in _NEW_READ_PERMISSIONS]
    conn.execute(
        sa.text(
            """
            DELETE FROM role_permissions rp
             USING permissions p
             WHERE rp.permission_id = p.id
               AND p.name = ANY(:names)
            """
        ),
        {"names": names},
    )
    conn.execute(
        sa.text("DELETE FROM permissions WHERE name = ANY(:names)"),
        {"names": names},
    )
