"""S15: key login_throttle by source address and username.

Revision ID: 0123_login_throttle_by_source
Revises: 0122_parser_read_policies

Failed sign-ins lock a username only for the address they came from.
Primary key becomes (username_normalized, source_address).

Rows are transient failure counters and locks. Upgrade deletes them: each
was a lock on the username for every caller, which is what this revision
removes. Downgrade deletes them too, because rows from several addresses
cannot be merged into one row per username.

0122 is parser read policies on main, so this revision is 0123.
"""
from alembic import op
import sqlalchemy as sa

revision = "0123_login_throttle_by_source"
down_revision = "0122_parser_read_policies"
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
