"""Containers: the creator clause no longer outlives project access.

Revision ID: 0124_containers_select_project
Revises: 0123_login_throttle_by_source

0064 let containers_select match ``created_by = current_user_id()`` on its
own. A project-scoped lab user removed from project_users kept reading the
name, description, grid position, concentration, and amount of every
container they had created, including values later written by peers.

SELECT now requires is_admin() or project access through the container's
contents. The creator may still read a container only while it has no
contents at all and while they still have access to some project. That is
the window between INSERT and the first contents row: INSERT ... RETURNING
on create, and POST /containers followed by POST /containers/{id}/contents.

Emptiness is checked with a SECURITY DEFINER helper. A plain NOT EXISTS in
the policy would run under the caller's contents policy, so a container
whose samples the caller can no longer see would look empty to them.

UPDATE WITH CHECK drops its created_by clause to match its USING. INSERT is
unchanged: the creator may insert a row stamped with their own id. DELETE
already required project access.
"""
from alembic import op

revision = "0124_containers_select_project"
down_revision = "0123_login_throttle_by_source"
branch_labels = None
depends_on = None

_CONTENTS_ACCESS = """EXISTS (
    SELECT 1 FROM contents c
    JOIN samples s ON c.sample_id = s.id
    WHERE c.container_id = containers.id
    AND has_project_access(s.project_id)
)"""

_UNFILLED_FN = """
CREATE OR REPLACE FUNCTION public.creator_may_fill_container(
    container_uuid UUID,
    creator_uuid UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    actor UUID := public.current_user_id();
BEGIN
    IF creator_uuid IS NULL OR creator_uuid IS DISTINCT FROM actor THEN
        RETURN FALSE;
    END IF;

    -- A stored row must also be the caller's. During INSERT ... RETURNING the
    -- row is not stored yet, so only the stamped creator is checked.
    IF EXISTS (
        SELECT 1 FROM public.containers k
        WHERE k.id = container_uuid
          AND k.created_by IS DISTINCT FROM actor
    ) THEN
        RETURN FALSE;
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.contents c WHERE c.container_id = container_uuid
    ) THEN
        RETURN FALSE;
    END IF;

    IF public.is_admin() THEN
        RETURN TRUE;
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.users u
        WHERE u.id = actor
          AND u.client_id = '00000000-0000-0000-0000-000000000001'::UUID
    ) THEN
        RETURN TRUE;
    END IF;

    RETURN EXISTS (
        SELECT 1 FROM public.projects p
        WHERE public.has_project_access(p.id)
    );
END;
$$;
"""


def _create_split_policies(select_using: str, update_check: str) -> None:
    op.execute(
        f"""
        CREATE POLICY containers_select ON containers
        FOR SELECT
        USING ({select_using});
        """
    )
    op.execute(
        f"""
        CREATE POLICY containers_update ON containers
        FOR UPDATE
        USING (
            is_admin()
            OR {_CONTENTS_ACCESS}
        )
        WITH CHECK ({update_check});
        """
    )


def upgrade() -> None:
    op.execute(_UNFILLED_FN)
    op.execute(
        "REVOKE EXECUTE ON FUNCTION public.creator_may_fill_container(UUID, UUID) "
        "FROM PUBLIC"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'lims_app') THEN
                GRANT EXECUTE ON FUNCTION
                    public.creator_may_fill_container(UUID, UUID) TO lims_app;
            END IF;
        END $$;
        """
    )

    op.execute("DROP POLICY IF EXISTS containers_select ON containers;")
    op.execute("DROP POLICY IF EXISTS containers_update ON containers;")
    _create_split_policies(
        select_using=f"""
            is_admin()
            OR {_CONTENTS_ACCESS}
            OR creator_may_fill_container(containers.id, containers.created_by)
        """,
        update_check=f"""
            is_admin()
            OR {_CONTENTS_ACCESS}
        """,
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS containers_select ON containers;")
    op.execute("DROP POLICY IF EXISTS containers_update ON containers;")
    _create_split_policies(
        select_using=f"""
            is_admin()
            OR created_by = current_user_id()
            OR {_CONTENTS_ACCESS}
        """,
        update_check=f"""
            is_admin()
            OR created_by = current_user_id()
            OR {_CONTENTS_ACCESS}
        """,
    )
    op.execute(
        "DROP FUNCTION IF EXISTS public.creator_may_fill_container(UUID, UUID);"
    )
