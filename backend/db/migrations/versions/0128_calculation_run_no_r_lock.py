"""A calculation that calls no R route records no lock hash (calculations S9).

Revision ID: 0128_calculation_run_no_r_lock
Revises: 0127_calculation_attempts

A calculation run checks the R service once, and only when at least one
calculation in the run calls an R route. A run with no R stage never calls R,
so its attempts have no lock hash and no built image digest. The two are both
present or both absent. A test-case outcome has the same choice: no lock hash
when the configuration called no R route.

Downgrade deletes attempts that have no lock hash (and clears the row link to
them) so the columns can be required again. Test-case outcomes with no lock
hash are deleted too.
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0128_calculation_run_no_r_lock"
down_revision = "0127_calculation_attempts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("calculation_attempts", "lock_hash", existing_type=sa.String(length=64), nullable=True)
    op.alter_column(
        "calculation_attempts", "built_image_digest", existing_type=sa.String(length=71), nullable=True
    )
    op.drop_constraint("ck_calculation_attempts_hashes", "calculation_attempts", type_="check")
    op.create_check_constraint(
        "ck_calculation_attempts_hashes",
        "calculation_attempts",
        "(lock_hash IS NULL) = (built_image_digest IS NULL) AND "
        "(lock_hash IS NULL OR lock_hash ~ '^[0-9a-f]{64}$') AND "
        "(built_image_digest IS NULL OR built_image_digest ~ '^sha256:[0-9a-f]{64}$')",
    )
    op.alter_column(
        "calculation_test_case_results", "lock_hash", existing_type=sa.String(length=64), nullable=True
    )
    op.drop_constraint(
        "ck_calculation_test_case_results_hash", "calculation_test_case_results", type_="check"
    )
    op.create_check_constraint(
        "ck_calculation_test_case_results_hash",
        "calculation_test_case_results",
        "lock_hash IS NULL OR lock_hash ~ '^[0-9a-f]{64}$'",
    )


def downgrade() -> None:
    op.execute(
        "UPDATE result_entries SET calculation_attempt_id = NULL "
        "WHERE calculation_attempt_id IN ("
        "SELECT id FROM calculation_attempts WHERE lock_hash IS NULL OR built_image_digest IS NULL)"
    )
    op.execute(
        "DELETE FROM calculation_attempts WHERE lock_hash IS NULL OR built_image_digest IS NULL"
    )
    op.drop_constraint("ck_calculation_attempts_hashes", "calculation_attempts", type_="check")
    op.create_check_constraint(
        "ck_calculation_attempts_hashes",
        "calculation_attempts",
        "lock_hash ~ '^[0-9a-f]{64}$' AND built_image_digest ~ '^sha256:[0-9a-f]{64}$'",
    )
    op.alter_column("calculation_attempts", "lock_hash", existing_type=sa.String(length=64), nullable=False)
    op.alter_column(
        "calculation_attempts", "built_image_digest", existing_type=sa.String(length=71), nullable=False
    )
    op.execute("DELETE FROM calculation_test_case_results WHERE lock_hash IS NULL")
    op.drop_constraint(
        "ck_calculation_test_case_results_hash", "calculation_test_case_results", type_="check"
    )
    op.create_check_constraint(
        "ck_calculation_test_case_results_hash",
        "calculation_test_case_results",
        "lock_hash ~ '^[0-9a-f]{64}$'",
    )
    op.alter_column(
        "calculation_test_case_results", "lock_hash", existing_type=sa.String(length=64), nullable=False
    )
