"""An Admin releases an analysis; a new version clears that release.

Revision ID: 0129_analysis_release
Revises: 0128_calculation_run_no_r_lock

Marc, 2026-12-01. ``analyses.released_on`` and ``analyses.released_by`` are both
null or both set. Releasing sets both: the database clock and the Admin.
That write is not a new analysis version. A committed change that increments
``analyses.version`` clears both. The application role cannot set the columns
except through the release flag, and only an Admin, as ``current_user_id()``,
can do that. The version bump is what clears them.

Downgrade restores the 0125 version function and drops the columns. A release
on the current row is discarded.
"""
from __future__ import annotations

import importlib.util
import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0129_analysis_release"
down_revision = "0128_calculation_run_no_r_lock"
branch_labels = None
depends_on = None

APP_ROLE = "lims_app"

_CATALOG_ADDED = (
    ("analyses", "released_on"),
    ("analyses", "released_by"),
)

# Left out of the version comparison. Release is not a change to the analysis
# content. A content change clears it in the same update that bumps the version.
_EXCLUDED = (
    "ARRAY['version', 'created_at', 'created_by', 'modified_at', 'modified_by', "
    "'released_on', 'released_by']"
)

_COMPARABLE_FN = f"""
CREATE OR REPLACE FUNCTION public.analysis_snapshot_comparable(snap jsonb)
RETURNS jsonb
LANGUAGE sql
IMMUTABLE
AS $$
    SELECT jsonb_build_object(
               'analysis', coalesce(snap -> 'analysis', '{{}}'::jsonb) - {_EXCLUDED}::text[],
               'analytes', coalesce(
                   (SELECT jsonb_agg(t.elem - {_EXCLUDED}::text[] ORDER BY t.ord)
                      FROM jsonb_array_elements(coalesce(snap -> 'analytes', '[]'::jsonb))
                           WITH ORDINALITY AS t(elem, ord)),
                   '[]'::jsonb)
           )
$$;
"""

_RECORD_VERSION_FN = """
CREATE OR REPLACE FUNCTION public.record_analysis_version()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    aid uuid;
    marker text;
    new_version integer;
    last_snap jsonb;
    snap jsonb;
BEGIN
    IF TG_TABLE_NAME = 'analyses' THEN
        aid := NEW.id;
    ELSIF TG_OP = 'DELETE' THEN
        aid := OLD.analysis_id;
    ELSE
        aid := NEW.analysis_id;
    END IF;

    marker := 'lims.av_' || replace(aid::text, '-', '_');
    IF coalesce(current_setting(marker, true), '') <> '' THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.analyses a WHERE a.id = aid) THEN
        RETURN NULL;
    END IF;
    PERFORM set_config(marker, '1', true);

    PERFORM 1 FROM public.analyses a WHERE a.id = aid FOR UPDATE;

    IF TG_TABLE_NAME = 'analyses' AND TG_OP = 'INSERT' THEN
        SELECT a.version INTO new_version FROM public.analyses a WHERE a.id = aid;
    ELSE
        SELECT v.snapshot INTO last_snap
          FROM public.analysis_versions v
         WHERE v.analysis_id = aid
         ORDER BY v.version DESC
         LIMIT 1;
        IF last_snap IS NOT NULL
           AND public.analysis_snapshot_comparable(last_snap)
               = public.analysis_snapshot_comparable(public.analysis_snapshot_of(aid)) THEN
            RETURN NULL;
        END IF;

        PERFORM set_config('lims.analysis_version_bump', 'on', true);
        UPDATE public.analyses
           SET version = version + 1,
               released_on = NULL,
               released_by = NULL
         WHERE id = aid
        RETURNING version INTO new_version;
        PERFORM set_config('lims.analysis_version_bump', 'off', true);
    END IF;

    snap := public.analysis_snapshot_of(aid);
    INSERT INTO public.analysis_versions (analysis_id, version, snapshot, created_by)
    VALUES (
        aid,
        new_version,
        snap,
        (SELECT u.id FROM public.users u WHERE u.id = public.current_user_id())
    );
    RETURN NULL;
END;
$$;
"""

_RELEASE_FLAG_FN = """
CREATE OR REPLACE FUNCTION public.analysis_release_allowed()
RETURNS boolean
LANGUAGE sql
STABLE
AS $$
    SELECT coalesce(current_setting('lims.analysis_release', true), '') = 'on'
$$;
"""

_RELEASE_GUARD_FN = """
CREATE OR REPLACE FUNCTION public.guard_analysis_release()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF public.skip_app_row_guard() THEN
        RETURN NEW;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.released_on IS NOT NULL OR NEW.released_by IS NOT NULL THEN
            RAISE EXCEPTION 'analysis_release_required'
                USING ERRCODE = '42501',
                      DETAIL = 'A new analysis is not released. An Admin releases it.';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.released_on IS NOT DISTINCT FROM OLD.released_on
       AND NEW.released_by IS NOT DISTINCT FROM OLD.released_by THEN
        RETURN NEW;
    END IF;
    IF NEW.released_on IS NULL AND NEW.released_by IS NULL
       AND public.analysis_version_bump_allowed() THEN
        RETURN NEW;
    END IF;
    IF NOT public.analysis_release_allowed() THEN
        RAISE EXCEPTION 'analysis_release_required'
            USING ERRCODE = '42501',
                  DETAIL = 'released_on and released_by are set by releasing the analysis, not by a write.';
    END IF;
    IF NOT public.is_admin() THEN
        RAISE EXCEPTION 'analysis_release_required'
            USING ERRCODE = '42501',
                  DETAIL = 'Only an Admin may release an analysis.';
    END IF;
    IF NEW.released_by IS DISTINCT FROM public.current_user_id() THEN
        RAISE EXCEPTION 'analysis_release_required'
            USING ERRCODE = '42501',
                  DETAIL = 'released_by is the Admin who releases the analysis.';
    END IF;
    IF NEW.released_on IS NULL OR NEW.released_by IS NULL THEN
        RAISE EXCEPTION 'analysis_release_required'
            USING ERRCODE = '42501',
                  DETAIL = 'released_on and released_by are both set, or both empty.';
    END IF;
    RETURN NEW;
END;
$$;
"""


def _m0123():
    path = os.path.join(os.path.dirname(__file__), "0123_result_entry_data_model.py")
    spec = importlib.util.spec_from_file_location("_m0123_for_0129", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _m0125():
    path = os.path.join(os.path.dirname(__file__), "0125_analysis_version_no_change.py")
    spec = importlib.util.spec_from_file_location("_m0125_for_0129", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _function_grants(signature: str) -> None:
    op.execute(f"REVOKE EXECUTE ON FUNCTION public.{signature} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION public.{signature} TO {APP_ROLE}")


def upgrade() -> None:
    op.add_column("analyses", sa.Column("released_on", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "analyses",
        sa.Column(
            "released_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_analyses_released_both",
        "analyses",
        "(released_on IS NULL AND released_by IS NULL) OR "
        "(released_on IS NOT NULL AND released_by IS NOT NULL)",
    )
    op.execute(_COMPARABLE_FN)
    op.execute(_RECORD_VERSION_FN)
    _function_grants("record_analysis_version()")
    op.execute(_RELEASE_FLAG_FN)
    _function_grants("analysis_release_allowed()")
    op.execute(_RELEASE_GUARD_FN)
    _function_grants("guard_analysis_release()")
    op.execute(
        "CREATE TRIGGER analyses_guard_release BEFORE INSERT OR UPDATE ON analyses "
        "FOR EACH ROW EXECUTE FUNCTION public.guard_analysis_release()"
    )
    _m0123()._catalog_add(op.get_bind(), _CATALOG_ADDED)


def downgrade() -> None:
    _m0123()._catalog_remove(op.get_bind(), _CATALOG_ADDED)
    op.execute("DROP TRIGGER IF EXISTS analyses_guard_release ON analyses")
    op.execute("DROP FUNCTION IF EXISTS public.guard_analysis_release()")
    op.execute("DROP FUNCTION IF EXISTS public.analysis_release_allowed()")
    previous = _m0125()
    op.execute(previous._COMPARABLE_FN)
    op.execute(previous._RECORD_VERSION_FN)
    _function_grants("record_analysis_version()")
    op.drop_constraint("ck_analyses_released_both", "analyses", type_="check")
    op.drop_column("analyses", "released_by")
    op.drop_column("analyses", "released_on")
