"""Scope lims run checklist policies to the parent run's client.

Revision ID: 0132_run_checklist_client_scope
Revises: 0131_containers_select_project

lims_run_checklists and lims_run_checklist_steps had FOR ALL policies of
has_experiment_access() only, so any lab technician, lab manager, or
administrator could read and write every client's checklists. A row is now
visible and writable only to an administrator, or to a caller with
experiment access whose client matches the client of the user who created
the parent lims run. That is the lims_runs_access boundary (0049).

WITH CHECK repeats USING, so an INSERT or UPDATE cannot attach a checklist to
a run, or a step to a checklist, outside that boundary.

Revision id stays at or under 32 characters because
``alembic_version.version_num`` is varchar(32).
"""
from alembic import op

revision = "0132_run_checklist_client_scope"
down_revision = "0131_containers_select_project"
branch_labels = None
depends_on = None

_CALLER_CLIENT = """
    SELECT caller.client_id FROM users caller
    WHERE caller.id = current_user_id()
"""

_CHECKLIST_POLICY = f"""
    is_admin() OR (
        has_experiment_access() AND
        EXISTS (
            SELECT 1
            FROM lims_runs r
            JOIN users run_creator ON run_creator.id = r.created_by
            WHERE r.id = lims_run_checklists.lims_run_id
              AND run_creator.client_id = ({_CALLER_CLIENT})
        )
    )
"""

_STEP_POLICY = f"""
    is_admin() OR (
        has_experiment_access() AND
        EXISTS (
            SELECT 1
            FROM lims_run_checklists c
            JOIN lims_runs r ON r.id = c.lims_run_id
            JOIN users run_creator ON run_creator.id = r.created_by
            WHERE c.id = lims_run_checklist_steps.checklist_id
              AND run_creator.client_id = ({_CALLER_CLIENT})
        )
    )
"""


def upgrade() -> None:
    for table in ("lims_run_checklists", "lims_run_checklist_steps"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

    op.execute("DROP POLICY IF EXISTS lims_run_checklists_access ON lims_run_checklists")
    op.execute(f"""
        CREATE POLICY lims_run_checklists_access ON lims_run_checklists
        FOR ALL
        USING ({_CHECKLIST_POLICY})
        WITH CHECK ({_CHECKLIST_POLICY});
    """)

    op.execute(
        "DROP POLICY IF EXISTS lims_run_checklist_steps_access ON lims_run_checklist_steps"
    )
    op.execute(f"""
        CREATE POLICY lims_run_checklist_steps_access ON lims_run_checklist_steps
        FOR ALL
        USING ({_STEP_POLICY})
        WITH CHECK ({_STEP_POLICY});
    """)


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS lims_run_checklist_steps_access ON lims_run_checklist_steps")
    op.execute("""
        CREATE POLICY lims_run_checklist_steps_access ON lims_run_checklist_steps
        FOR ALL
        USING (has_experiment_access());
    """)
    op.execute("DROP POLICY IF EXISTS lims_run_checklists_access ON lims_run_checklists")
    op.execute("""
        CREATE POLICY lims_run_checklists_access ON lims_run_checklists
        FOR ALL
        USING (has_experiment_access());
    """)
