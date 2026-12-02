"""S15: key login_throttle by username and source address.

Revision ID: 0122_login_throttle_source
Revises: 0121_shared_reason_rules

Failures were counted per username only, so anyone who could reach
/auth/login could lock a known account for everyone. The primary key
becomes (username_normalized, source_address). Existing rows are
username-wide counters and locks with no source, so they are deleted;
they hold only short-lived lockout state. Downgrade deletes the
per-source rows for the same reason before restoring the old key.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0122_login_throttle_source"
down_revision = "0121_shared_reason_rules"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM login_throttle")
    op.add_column(
        "login_throttle",
        sa.Column(
            "source_address",
            sa.String(64),
            nullable=False,
            server_default="",
        ),
    )
    op.drop_constraint("login_throttle_pkey", "login_throttle", type_="primary")
    op.create_primary_key(
        "login_throttle_pkey",
        "login_throttle",
        ["username_normalized", "source_address"],
    )


def downgrade() -> None:
    op.execute("DELETE FROM login_throttle")
    op.drop_constraint("login_throttle_pkey", "login_throttle", type_="primary")
    op.drop_column("login_throttle", "source_address")
    op.create_primary_key(
        "login_throttle_pkey",
        "login_throttle",
        ["username_normalized"],
    )
