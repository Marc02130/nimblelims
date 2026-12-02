"""Migration 0129: release columns, both-or-neither, and clear on version bump."""
from __future__ import annotations

from sqlalchemy import text

from tests.test_calculation_config_s7_db import _commit_analysis, _versions
from tests.test_calculation_result_entry_s6_db import _as_app, _refused


def test_release_columns_are_both_or_neither(migrated_engine):
    ids, cleanup = _commit_analysis(migrated_engine)
    try:
        with migrated_engine.connect() as conn:
            _refused(
                conn,
                "UPDATE analyses SET released_on = now() WHERE id = :a",
                {"a": ids["analysis"]},
                "ck_analyses_released_both",
            )
            _refused(
                conn,
                "UPDATE analyses SET released_by = :u WHERE id = :a",
                {"a": ids["analysis"], "u": ids["admin"]},
                "ck_analyses_released_both",
            )
    finally:
        cleanup()


def _with_client(conn, ids):
    ids["client"] = conn.execute(text("SELECT id FROM clients ORDER BY created_at, id LIMIT 1")).scalar_one()
    return ids


def test_the_app_role_cannot_release_without_the_flag_or_without_being_admin(migrated_engine):
    ids, cleanup = _commit_analysis(migrated_engine)
    try:
        with migrated_engine.connect() as conn:
            _with_client(conn, ids)
            tech = conn.execute(
                text(
                    "SELECT u.id FROM users u JOIN roles r ON r.id = u.role_id "
                    "WHERE r.name = 'Lab Technician' ORDER BY u.created_at LIMIT 1"
                )
            ).scalar_one()
            with _as_app(conn, ids):
                _refused(
                    conn,
                    "UPDATE analyses SET released_on = now(), released_by = :u WHERE id = :a",
                    {"a": ids["analysis"], "u": ids["admin"]},
                    "analysis_release_required",
                )
                conn.execute(text("SELECT set_config('lims.analysis_release', 'on', true)"))
                conn.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": str(tech)})
                _refused(
                    conn,
                    "UPDATE analyses SET released_on = now(), released_by = :u WHERE id = :a",
                    {"a": ids["analysis"], "u": tech},
                    "analysis_release_required",
                )
    finally:
        cleanup()


def test_releasing_does_not_bump_the_version_and_a_change_clears_it(migrated_engine):
    ids, cleanup = _commit_analysis(migrated_engine)
    try:
        with migrated_engine.begin() as conn:
            _with_client(conn, ids)
            with _as_app(conn, ids):
                conn.execute(text("SELECT set_config('lims.analysis_release', 'on', true)"))
                conn.execute(
                    text("UPDATE analyses SET released_on = now(), released_by = :u WHERE id = :a"),
                    {"a": ids["analysis"], "u": ids["admin"]},
                )
        version, rows = _versions(migrated_engine, ids["analysis"])
        assert version == 1
        assert [row[0] for row in rows] == [1]
        with migrated_engine.connect() as conn:
            released_by = conn.execute(
                text("SELECT released_by FROM analyses WHERE id = :a AND released_on IS NOT NULL"),
                {"a": ids["analysis"]},
            ).scalar_one()
        assert released_by == ids["admin"]

        with migrated_engine.begin() as conn:
            _with_client(conn, ids)
            with _as_app(conn, ids):
                conn.execute(
                    text("UPDATE analyses SET method = 'changed' WHERE id = :a"),
                    {"a": ids["analysis"]},
                )
        version, rows = _versions(migrated_engine, ids["analysis"])
        assert version == 2
        assert [row[0] for row in rows] == [1, 2]
        with migrated_engine.connect() as conn:
            cleared = conn.execute(
                text("SELECT released_on, released_by FROM analyses WHERE id = :a"),
                {"a": ids["analysis"]},
            ).one()
        assert cleared == (None, None)
    finally:
        cleanup()
