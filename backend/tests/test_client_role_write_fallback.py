"""Client portal users must not receive write permissions in place of read ones.

Migration 0013 grants test:assign, result:review, and project:manage to the
Client role when test:read, result:read, and project:read are missing. Those
read permissions are not created first, and no later migration removes the
write grants. A signed-in Client can then create tests, mark them complete
(which can move the sample to Reviewed), and create or change that client's
projects and client-projects.

These tests exercise that path on a fully migrated database as the runtime
role. They fail while the write grants remain, and they pass once the Client
role holds only the read permissions the seed described.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.bootstrap_roles import (
    TEST_APP_PASSWORD,
    TEST_MIGRATE_PASSWORD,
    migrate_database_url,
)
from app.core.security import get_password_hash
from app.database import _apply_rls_gucs_on_begin, get_db
from app.main import app

# Obvious placeholder. Not a deployed credential.
_PLACEHOLDER_PASSWORD = "placeholder"

_FORBIDDEN = frozenset({"test:assign", "result:review", "project:manage"})
_REQUIRED_READ = frozenset(
    {"sample:read", "test:read", "result:read", "project:read", "batch:read"}
)
_LAB_SETTINGS_ID = "b1a16ae0-0000-4000-8000-000000000001"
_PAST = "2020-06-01T12:00:00+00:00"


def _ensure_runtime_grants(migrated_engine) -> None:
    """Match start.sh: lims_app receives DML after migrations."""
    from ensure_lims_app_role import ensure_lims_app_role

    previous_migrate = os.environ.get("MIGRATE_DATABASE_URL")
    previous_app = os.environ.get("LIMS_APP_PASSWORD")
    previous_rotate = os.environ.get("ENSURE_LIMS_APP_PASSWORD_ROTATE")
    os.environ["MIGRATE_DATABASE_URL"] = migrate_database_url(
        migrated_engine, TEST_MIGRATE_PASSWORD
    )
    os.environ["LIMS_APP_PASSWORD"] = TEST_APP_PASSWORD
    os.environ.pop("ENSURE_LIMS_APP_PASSWORD_ROTATE", None)
    try:
        ensure_lims_app_role()
    finally:
        if previous_migrate is None:
            os.environ.pop("MIGRATE_DATABASE_URL", None)
        else:
            os.environ["MIGRATE_DATABASE_URL"] = previous_migrate
        if previous_app is None:
            os.environ.pop("LIMS_APP_PASSWORD", None)
        else:
            os.environ["LIMS_APP_PASSWORD"] = previous_app
        if previous_rotate is None:
            os.environ.pop("ENSURE_LIMS_APP_PASSWORD_ROTATE", None)
        else:
            os.environ["ENSURE_LIMS_APP_PASSWORD_ROTATE"] = previous_rotate


def _app_engine(migrated_engine):
    url = migrated_engine.url.set(
        username="lims_app", password=TEST_APP_PASSWORD
    ).render_as_string(hide_password=False)
    return create_engine(url, poolclass=NullPool)


def _client_permission_names(conn) -> set[str]:
    rows = conn.execute(
        text(
            """
            SELECT p.name
              FROM permissions p
              JOIN role_permissions rp ON rp.permission_id = p.id
              JOIN roles r ON r.id = rp.role_id
             WHERE r.name = 'Client'
            """
        )
    ).all()
    return {row[0] for row in rows}


def _entry_id(conn, list_name: str, entry_name: str) -> str:
    found = conn.execute(
        text(
            """
            SELECT e.id::text
              FROM list_entries e
              JOIN lists l ON l.id = e.list_id
             WHERE l.name = :list_name
               AND e.name = :entry_name
               AND e.active = true
             LIMIT 1
            """
        ),
        {"list_name": list_name, "entry_name": entry_name},
    ).scalar()
    if not found:
        raise AssertionError(f"missing list entry {list_name}/{entry_name}")
    return found


def _scalar(conn, sql: str, params: dict):
    return conn.execute(text(sql), params).scalar()


def _assert_forbidden(response, action: str) -> None:
    assert response.status_code == 403, (
        f"{action} must be forbidden for a Client user; "
        f"got {response.status_code} {response.text[:800]}"
    )


@pytest.fixture(scope="module")
def runtime_migrated(migrated_engine):
    _ensure_runtime_grants(migrated_engine)
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(
            text(
                """
                INSERT INTO lab_settings (id, timezone)
                VALUES (:id, 'UTC')
                ON CONFLICT (id) DO UPDATE SET timezone = 'UTC'
                """
            ),
            {"id": _LAB_SETTINGS_ID},
        )
    yield migrated_engine


@pytest.fixture()
def portal(runtime_migrated):
    """A customer assigned the seeded Client role, plus their own sample."""
    suffix = uuid4().hex[:10]
    username = f"portal-{suffix}"
    password_hash = get_password_hash(_PLACEHOLDER_PASSWORD)
    engine = runtime_migrated
    with engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        role_id = conn.execute(
            text("SELECT id::text FROM roles WHERE name = 'Client'")
        ).scalar()
        assert role_id, "Client role was not seeded"
        project_status = _entry_id(conn, "project_status", "Active")
        sample_status = _entry_id(conn, "sample_status", "Received")
        reviewed_status = _entry_id(conn, "sample_status", "Reviewed")
        sample_type = _entry_id(conn, "sample_types", "Blood")
        in_process = _entry_id(conn, "test_status", "In Process")
        complete = _entry_id(conn, "test_status", "Complete")
        org_id = str(uuid4())
        other_org_id = str(uuid4())
        user_id = str(uuid4())
        project_id = str(uuid4())
        other_project_id = str(uuid4())
        sample_id = str(uuid4())
        other_sample_id = str(uuid4())
        analysis_id = str(uuid4())
        other_analysis_id = str(uuid4())
        test_id = str(uuid4())
        other_test_id = str(uuid4())
        client_project_id = str(uuid4())
        conn.execute(
            text(
                """
                INSERT INTO clients (
                    id, name, description, active, created_at, modified_at, billing_info
                )
                VALUES (:id, :name, 'customer org', true, NOW(), NOW(), '{}'::jsonb)
                """
            ),
            {"id": org_id, "name": f"Portal Org {suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO clients (
                    id, name, description, active, created_at, modified_at, billing_info
                )
                VALUES (:id, :name, 'other customer', true, NOW(), NOW(), '{}'::jsonb)
                """
            ),
            {"id": other_org_id, "name": f"Other Org {suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO users (
                    id, name, username, email, password_hash, role_id, client_id,
                    active, must_change_password, password_epoch, created_at, modified_at
                )
                VALUES (
                    :id, :name, :username, :email, :password_hash, :role_id, :client_id,
                    true, false, 0, NOW(), NOW()
                )
                """
            ),
            {
                "id": user_id,
                "name": f"Portal User {suffix}",
                "username": username,
                "email": f"{username}@example.com",
                "password_hash": password_hash,
                "role_id": role_id,
                "client_id": org_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO projects (
                    id, name, description, active, created_at, modified_at,
                    start_date, client_id, status, created_by, modified_by
                )
                VALUES (
                    :id, :name, 'original', true, NOW(), NOW(),
                    DATE '2020-06-01', :client_id, :status, :user_id, :user_id
                )
                """
            ),
            {
                "id": project_id,
                "name": f"Portal Project {suffix}",
                "client_id": org_id,
                "status": project_status,
                "user_id": user_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO projects (
                    id, name, description, active, created_at, modified_at,
                    start_date, client_id, status, created_by, modified_by
                )
                VALUES (
                    :id, :name, 'other-original', true, NOW(), NOW(),
                    DATE '2020-06-01', :client_id, :status, :user_id, :user_id
                )
                """
            ),
            {
                "id": other_project_id,
                "name": f"Other Project {suffix}",
                "client_id": other_org_id,
                "status": project_status,
                "user_id": user_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO client_projects (
                    id, name, description, active, created_at, modified_at,
                    client_id, created_by, modified_by
                )
                VALUES (
                    :id, :name, 'cp-original', true, NOW(), NOW(),
                    :client_id, :user_id, :user_id
                )
                """
            ),
            {
                "id": client_project_id,
                "name": f"Portal CP {suffix}",
                "client_id": org_id,
                "user_id": user_id,
            },
        )
        for sid, pid, sname in (
            (sample_id, project_id, f"Portal Sample {suffix}"),
            (other_sample_id, other_project_id, f"Other Sample {suffix}"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO samples (
                        id, name, active, created_at, modified_at,
                        sample_type, status, project_id, created_by, modified_by
                    )
                    VALUES (
                        :id, :name, true, NOW(), NOW(),
                        :sample_type, :status, :project_id, :user_id, :user_id
                    )
                    """
                ),
                {
                    "id": sid,
                    "name": sname,
                    "sample_type": sample_type,
                    "status": sample_status,
                    "project_id": pid,
                    "user_id": user_id,
                },
            )
        for aid, aname in (
            (analysis_id, f"Portal Analysis {suffix}"),
            (other_analysis_id, f"Portal Analysis B {suffix}"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO analyses (
                        id, name, active, created_at, modified_at, created_by, modified_by
                    )
                    VALUES (:id, :name, true, NOW(), NOW(), :user_id, :user_id)
                    """
                ),
                {"id": aid, "name": aname, "user_id": user_id},
            )
        conn.execute(
            text(
                """
                INSERT INTO tests (
                    id, name, active, created_at, modified_at,
                    sample_id, analysis_id, status, created_by, modified_by
                )
                VALUES (
                    :id, :name, true, NOW(), NOW(),
                    :sample_id, :analysis_id, :status, :user_id, :user_id
                )
                """
            ),
            {
                "id": test_id,
                "name": f"Portal Test {suffix}",
                "sample_id": sample_id,
                "analysis_id": analysis_id,
                "status": in_process,
                "user_id": user_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO tests (
                    id, name, active, created_at, modified_at,
                    sample_id, analysis_id, status, created_by, modified_by
                )
                VALUES (
                    :id, :name, true, NOW(), NOW(),
                    :sample_id, :analysis_id, :status, :user_id, :user_id
                )
                """
            ),
            {
                "id": other_test_id,
                "name": f"Other Test {suffix}",
                "sample_id": other_sample_id,
                "analysis_id": analysis_id,
                "status": in_process,
                "user_id": user_id,
            },
        )

    app_engine = _app_engine(engine)
    PortalSession = sessionmaker(autocommit=False, autoflush=False, bind=app_engine)
    event.listen(PortalSession, "after_begin", _apply_rls_gucs_on_begin)
    session = PortalSession()

    def override_get_db():
        from app.core.lab_time import publish_lab_zone

        publish_lab_zone(session)
        try:
            yield session
        finally:
            session.rollback()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            login = client.post(
                "/auth/login",
                json={"username": username, "password": _PLACEHOLDER_PASSWORD},
            )
            assert login.status_code == 200, login.text
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            yield {
                "engine": engine,
                "client": client,
                "headers": headers,
                "login": login.json(),
                "suffix": suffix,
                "org_id": org_id,
                "other_org_id": other_org_id,
                "user_id": user_id,
                "project_id": project_id,
                "other_project_id": other_project_id,
                "sample_id": sample_id,
                "analysis_id": analysis_id,
                "other_analysis_id": other_analysis_id,
                "test_id": test_id,
                "other_test_id": other_test_id,
                "client_project_id": client_project_id,
                "project_status": project_status,
                "sample_status": sample_status,
                "reviewed_status": reviewed_status,
                "in_process": in_process,
                "complete": complete,
            }
    finally:
        app.dependency_overrides.clear()
        session.close()
        app_engine.dispose()


def test_migrated_client_role_has_read_permissions_only(runtime_migrated):
    with runtime_migrated.connect() as conn:
        names = _client_permission_names(conn)
    assert _FORBIDDEN.isdisjoint(names), (
        f"Client role still holds write permissions: {sorted(names & _FORBIDDEN)}"
    )
    missing = _REQUIRED_READ - names
    assert not missing, f"Client role is missing read permissions: {sorted(missing)}"


def test_client_login_does_not_receive_write_permissions(portal):
    assert portal["login"]["role"] == "Client"
    names = set(portal["login"]["permissions"])
    assert _FORBIDDEN.isdisjoint(names), (
        f"login granted write permissions: {sorted(names & _FORBIDDEN)}"
    )
    missing = _REQUIRED_READ - names
    assert not missing, f"login is missing read permissions: {sorted(missing)}"


def test_client_cannot_create_a_test_on_their_sample(portal):
    name = f"Client Created Test {portal['suffix']}"
    response = portal["client"].post(
        "/tests/",
        headers=portal["headers"],
        json={
            "name": name,
            "sample_id": portal["sample_id"],
            "analysis_id": portal["other_analysis_id"],
            "status": portal["in_process"],
        },
    )
    _assert_forbidden(response, "POST /tests/")
    with portal["engine"].connect() as conn:
        count = _scalar(
            conn,
            "SELECT count(*) FROM tests WHERE name = :name",
            {"name": name},
        )
    assert count == 0


def test_client_cannot_assign_a_test_to_their_sample(portal):
    before = None
    with portal["engine"].connect() as conn:
        before = _scalar(
            conn,
            "SELECT count(*) FROM tests WHERE sample_id = :sample_id",
            {"sample_id": portal["sample_id"]},
        )
    response = portal["client"].post(
        "/tests/assign",
        headers=portal["headers"],
        json={
            "sample_id": portal["sample_id"],
            "analysis_id": portal["other_analysis_id"],
        },
    )
    _assert_forbidden(response, "POST /tests/assign")
    with portal["engine"].connect() as conn:
        after = _scalar(
            conn,
            "SELECT count(*) FROM tests WHERE sample_id = :sample_id",
            {"sample_id": portal["sample_id"]},
        )
    assert after == before


def test_client_cannot_mark_an_in_process_test_complete(portal):
    response = portal["client"].patch(
        f"/tests/{portal['test_id']}/review",
        headers=portal["headers"],
        json={"review_date": _PAST, "notes": "customer approval"},
    )
    with portal["engine"].connect() as conn:
        test_status = _scalar(
            conn,
            "SELECT status::text FROM tests WHERE id = :id",
            {"id": portal["test_id"]},
        )
        review_date = _scalar(
            conn,
            "SELECT review_date FROM tests WHERE id = :id",
            {"id": portal["test_id"]},
        )
    _assert_forbidden(response, "PATCH /tests/{id}/review")
    assert test_status == portal["in_process"]
    assert review_date is None


def test_client_cannot_review_their_test_or_move_the_sample_to_reviewed(portal):
    # The review handler counts incomplete tests before flush. A test that is
    # already Complete is the case that also sets the sample to Reviewed.
    with portal["engine"].begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(
            text("UPDATE tests SET status = :status WHERE id = :id"),
            {"status": portal["complete"], "id": portal["test_id"]},
        )
    response = portal["client"].patch(
        f"/tests/{portal['test_id']}/review",
        headers=portal["headers"],
        json={"review_date": _PAST, "notes": "customer approval"},
    )
    with portal["engine"].connect() as conn:
        test_status = _scalar(
            conn,
            "SELECT status::text FROM tests WHERE id = :id",
            {"id": portal["test_id"]},
        )
        untouched_status = _scalar(
            conn,
            "SELECT status::text FROM tests WHERE id = :id",
            {"id": portal["other_test_id"]},
        )
        sample_status = _scalar(
            conn,
            "SELECT status::text FROM samples WHERE id = :id",
            {"id": portal["sample_id"]},
        )
        review_date = _scalar(
            conn,
            "SELECT review_date FROM tests WHERE id = :id",
            {"id": portal["test_id"]},
        )
    assert response.status_code == 403, (
        "PATCH /tests/{id}/review must be forbidden for a Client user; "
        f"got {response.status_code}; persisted test status {test_status} "
        f"(in process {portal['in_process']}, complete {portal['complete']}); "
        f"sample status {sample_status} "
        f"(received {portal['sample_status']}, reviewed {portal['reviewed_status']}); "
        f"review_date {review_date}"
    )
    assert test_status == portal["complete"]
    assert review_date is None
    assert sample_status == portal["sample_status"]
    assert untouched_status == portal["in_process"]


def test_client_cannot_review_another_organizations_test(portal):
    response = portal["client"].patch(
        f"/tests/{portal['other_test_id']}/review",
        headers=portal["headers"],
        json={"review_date": _PAST},
    )
    assert response.status_code in (403, 404), response.text
    with portal["engine"].connect() as conn:
        status = _scalar(
            conn,
            "SELECT status::text FROM tests WHERE id = :id",
            {"id": portal["other_test_id"]},
        )
    assert status == portal["in_process"]


def test_client_cannot_create_a_project_for_their_organization(portal):
    name = f"Client Created Project {portal['suffix']}"
    response = portal["client"].post(
        "/projects",
        headers=portal["headers"],
        json={
            "name": name,
            "description": "customer wrote this",
            "start_date": _PAST,
            "client_id": portal["org_id"],
            "status": portal["project_status"],
        },
    )
    _assert_forbidden(response, "POST /projects")
    with portal["engine"].connect() as conn:
        count = _scalar(
            conn,
            "SELECT count(*) FROM projects WHERE name = :name",
            {"name": name},
        )
    assert count == 0


def test_client_cannot_update_their_project(portal):
    response = portal["client"].patch(
        f"/projects/{portal['project_id']}",
        headers=portal["headers"],
        json={"description": "customer changed the project"},
    )
    _assert_forbidden(response, "PATCH /projects/{id}")
    with portal["engine"].connect() as conn:
        description = _scalar(
            conn,
            "SELECT description FROM projects WHERE id = :id",
            {"id": portal["project_id"]},
        )
        other = _scalar(
            conn,
            "SELECT description FROM projects WHERE id = :id",
            {"id": portal["other_project_id"]},
        )
    assert description == "original"
    assert other == "other-original"


def test_client_cannot_update_another_organizations_project(portal):
    response = portal["client"].patch(
        f"/projects/{portal['other_project_id']}",
        headers=portal["headers"],
        json={"description": "crossed the tenant boundary"},
    )
    assert response.status_code in (403, 404), response.text
    with portal["engine"].connect() as conn:
        description = _scalar(
            conn,
            "SELECT description FROM projects WHERE id = :id",
            {"id": portal["other_project_id"]},
        )
    assert description == "other-original"


def test_client_cannot_delete_their_project(portal):
    response = portal["client"].delete(
        f"/projects/{portal['project_id']}",
        headers=portal["headers"],
    )
    _assert_forbidden(response, "DELETE /projects/{id}")
    with portal["engine"].connect() as conn:
        active = _scalar(
            conn,
            "SELECT active FROM projects WHERE id = :id",
            {"id": portal["project_id"]},
        )
    assert active is True


def test_client_cannot_create_a_client_project(portal):
    name = f"Client Created CP {portal['suffix']}"
    response = portal["client"].post(
        "/client-projects",
        headers=portal["headers"],
        json={
            "name": name,
            "description": "customer grouping",
            "client_id": portal["org_id"],
        },
    )
    _assert_forbidden(response, "POST /client-projects")
    with portal["engine"].connect() as conn:
        count = _scalar(
            conn,
            "SELECT count(*) FROM client_projects WHERE name = :name",
            {"name": name},
        )
    assert count == 0


def test_client_cannot_update_their_client_project(portal):
    response = portal["client"].patch(
        f"/client-projects/{portal['client_project_id']}",
        headers=portal["headers"],
        json={"description": "customer changed the grouping"},
    )
    _assert_forbidden(response, "PATCH /client-projects/{id}")
    with portal["engine"].connect() as conn:
        description = _scalar(
            conn,
            "SELECT description FROM client_projects WHERE id = :id",
            {"id": portal["client_project_id"]},
        )
        active = _scalar(
            conn,
            "SELECT active FROM client_projects WHERE id = :id",
            {"id": portal["client_project_id"]},
        )
    assert description == "cp-original"
    assert active is True


def test_client_cannot_delete_their_client_project(portal):
    response = portal["client"].delete(
        f"/client-projects/{portal['client_project_id']}",
        headers=portal["headers"],
    )
    _assert_forbidden(response, "DELETE /client-projects/{id}")
    with portal["engine"].connect() as conn:
        active = _scalar(
            conn,
            "SELECT active FROM client_projects WHERE id = :id",
            {"id": portal["client_project_id"]},
        )
    assert active is True


def test_client_cannot_validate_a_result_with_review_permission(portal):
    response = portal["client"].post(
        "/results/validate",
        headers=portal["headers"],
        json={
            "test_id": portal["test_id"],
            "analyte_id": str(uuid4()),
            "raw_result": "1",
        },
    )
    _assert_forbidden(response, "POST /results/validate")


def test_client_cannot_record_or_route_asked_for(portal):
    """Asked-for already denies the Client role by name. That belt must hold
    even if test:assign remains, and no asked-for row may be written."""
    before = None
    with portal["engine"].connect() as conn:
        before = _scalar(
            conn,
            "SELECT count(*) FROM asked_for WHERE sample_id = :sample_id",
            {"sample_id": portal["sample_id"]},
        )
    created = portal["client"].post(
        "/v1/asked-for",
        headers=portal["headers"],
        json={
            "sample_id": portal["sample_id"],
            "analysis_id": portal["analysis_id"],
            "tat_days": 1,
        },
    )
    _assert_forbidden(created, "POST /v1/asked-for")
    cancelled = portal["client"].post(
        f"/v1/asked-for/{uuid4()}/cancel",
        headers=portal["headers"],
    )
    _assert_forbidden(cancelled, "POST /v1/asked-for/{id}/cancel")
    routed = portal["client"].post(
        f"/v1/asked-for/{uuid4()}/route",
        headers=portal["headers"],
        json={},
    )
    _assert_forbidden(routed, "POST /v1/asked-for/{id}/route")
    batched = portal["client"].post(
        "/v1/asked-for/route",
        headers=portal["headers"],
        json={"asked_for_ids": [str(uuid4())]},
    )
    _assert_forbidden(batched, "POST /v1/asked-for/route")
    with portal["engine"].connect() as conn:
        after = _scalar(
            conn,
            "SELECT count(*) FROM asked_for WHERE sample_id = :sample_id",
            {"sample_id": portal["sample_id"]},
        )
    assert after == before


def test_review_date_used_by_the_request_is_the_past_instant():
    """Guard the fixture clock so a future-date 422 cannot hide a successful review."""
    parsed = datetime.fromisoformat(_PAST)
    assert parsed < datetime.now(timezone.utc)
