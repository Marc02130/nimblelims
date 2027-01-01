"""Client-role users homed on the system client must not read other organizations.

The client-project list trusts ``client_projects_access``. That policy's
system-client branch does not check the caller's role. ``is_system_client_or_admin``
does the same for get-by-id. ``has_project_access`` and ``clients_access`` copy
the same branch, so a portal account on the system client also sees other
organizations' projects and client rows.

Not covered here: create, update, and delete of client projects. Those routes
require ``project:manage``, which the Client role does not hold.
``creator_may_fill_container`` repeats the system-client branch and is not called.
Sample, test, result, batch, and container policies call ``has_project_access``;
the function test below is the shared decision, and those HTTP routes are not called.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.rbac import (
    SYSTEM_CLIENT_ID,
    is_system_client_or_admin,
    validate_client_access,
)
from app.core.security import create_access_token
from app.database import get_db
from app.main import app

# Locked marker from the seed migrations. Not a password and not a hash.
_LOCKED_HASH = "!seed-locked"


def _user(role_name: str, client_id, *, active: bool = True):
    return SimpleNamespace(
        client_id=client_id,
        role=SimpleNamespace(name=role_name, active=active),
    )


def _headers(user_id, username: str, role_name: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": role_name,
            "permissions": [],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _visible(conn, user_id, statement: str, params: dict | None = None) -> list:
    """Run one statement as lims_app with the caller's row-level identity."""
    conn.execute(text("BEGIN"))
    try:
        conn.execute(text("SET LOCAL ROLE lims_app"))
        conn.execute(
            text("SELECT set_config('app.current_user_id', :user_id, true)"),
            {"user_id": str(user_id)},
        )
        rows = conn.execute(text(statement), params or {}).scalars().all()
        return list(rows)
    finally:
        conn.execute(text("ROLLBACK"))


@pytest.fixture(scope="module")
def portal_world(migrated_engine):
    """Two customer organizations, a portal user on each side of the shortcut.

    ``portal_on_system`` has the Client role and the system client, which is the
    account the policy treats as a lab employee. ``portal_on_customer`` has the
    same role on the customer that owns the study. ``lab_tech`` is a Lab
    Technician on the system client and is expected to keep that read.
    """
    suffix = uuid.uuid4().hex[:8]
    org_a = uuid.uuid4()
    org_b = uuid.uuid4()
    study_a = uuid.uuid4()
    study_b = uuid.uuid4()
    project_a = uuid.uuid4()
    portal_on_system = uuid.uuid4()
    portal_on_customer = uuid.uuid4()
    lab_tech = uuid.uuid4()
    study_a_name = f"000-foreign-study-{suffix}"
    study_b_name = f"000-own-study-{suffix}"
    study_a_description = f"foreign-study-description-{suffix}"
    study_b_description = f"own-study-description-{suffix}"
    org_a_name = f"Foreign Org {suffix}"
    org_b_name = f"Portal Org {suffix}"
    project_a_name = f"000-foreign-project-{suffix}"

    conn = migrated_engine.connect()
    trans = conn.begin()
    try:
        client_role = conn.execute(
            text("SELECT id FROM roles WHERE name = 'Client' AND active = true")
        ).scalar_one()
        tech_role = conn.execute(
            text("SELECT id FROM roles WHERE name = 'Lab Technician' AND active = true")
        ).scalar_one()
        status_id = conn.execute(text("SELECT id FROM list_entries LIMIT 1")).scalar_one()

        for org_id, org_name in ((org_a, org_a_name), (org_b, org_b_name)):
            conn.execute(
                text(
                    """
                    INSERT INTO clients (id, name, description, active, billing_info)
                    VALUES (:id, :name, :description, true, '{}'::jsonb)
                    """
                ),
                {
                    "id": str(org_id),
                    "name": org_name,
                    "description": f"customer {org_name}",
                },
            )

        users = (
            (portal_on_system, "Portal On System", "portal_sys", SYSTEM_CLIENT_ID, client_role),
            (portal_on_customer, "Portal On Customer", "portal_cust", org_b, client_role),
            (lab_tech, "Lab Tech System", "lab_tech_sys", SYSTEM_CLIENT_ID, tech_role),
        )
        for user_id, name, username, client_id, role_id in users:
            conn.execute(
                text(
                    """
                    INSERT INTO users (
                        id, name, username, email, password_hash, role_id, client_id,
                        active, must_change_password, password_epoch
                    )
                    VALUES (
                        :id, :name, :username, :email, :password_hash, :role_id, :client_id,
                        true, false, 0
                    )
                    """
                ),
                {
                    "id": str(user_id),
                    "name": f"{name} {suffix}",
                    "username": f"{username}_{suffix}",
                    "email": f"{username}_{suffix}@example.com",
                    "password_hash": _LOCKED_HASH,
                    "role_id": str(role_id),
                    "client_id": str(client_id),
                },
            )

        for study_id, study_name, description, client_id in (
            (study_a, study_a_name, study_a_description, org_a),
            (study_b, study_b_name, study_b_description, org_b),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO client_projects (
                        id, name, description, client_id, active, custom_attributes
                    )
                    VALUES (
                        :id, :name, :description, :client_id, true, '{}'::jsonb
                    )
                    """
                ),
                {
                    "id": str(study_id),
                    "name": study_name,
                    "description": description,
                    "client_id": str(client_id),
                },
            )

        conn.execute(
            text(
                """
                INSERT INTO projects (
                    id, name, description, client_id, client_project_id, status,
                    start_date, active
                )
                VALUES (
                    :id, :name, :description, :client_id, :client_project_id, :status,
                    CURRENT_DATE, true
                )
                """
            ),
            {
                "id": str(project_a),
                "name": project_a_name,
                "description": study_a_description,
                "client_id": str(org_a),
                "client_project_id": str(study_a),
                "status": str(status_id),
            },
        )
        # start.sh grants the runtime role every table after migrations.
        # lims_app stays NOBYPASSRLS, so the policies still apply.
        conn.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE "
                "ON ALL TABLES IN SCHEMA public TO lims_app"
            )
        )
        trans.commit()
    except Exception:
        trans.rollback()
        conn.close()
        raise

    world = {
        "suffix": suffix,
        "org_a": org_a,
        "org_b": org_b,
        "org_a_name": org_a_name,
        "org_b_name": org_b_name,
        "study_a": study_a,
        "study_b": study_b,
        "study_a_name": study_a_name,
        "study_b_name": study_b_name,
        "study_a_description": study_a_description,
        "study_b_description": study_b_description,
        "project_a": project_a,
        "project_a_name": project_a_name,
        "portal_on_system": portal_on_system,
        "portal_on_customer": portal_on_customer,
        "lab_tech": lab_tech,
        "portal_on_system_username": f"portal_sys_{suffix}",
        "portal_on_customer_username": f"portal_cust_{suffix}",
        "lab_tech_username": f"lab_tech_sys_{suffix}",
    }
    try:
        yield world
    finally:
        cleanup = migrated_engine.connect()
        done = cleanup.begin()
        try:
            cleanup.execute(text("DELETE FROM projects WHERE id = :id"), {"id": str(project_a)})
            for row_id in (study_a, study_b):
                cleanup.execute(
                    text("DELETE FROM client_projects WHERE id = :id"),
                    {"id": str(row_id)},
                )
            for row_id in (portal_on_system, portal_on_customer, lab_tech):
                cleanup.execute(
                    text("DELETE FROM users WHERE id = :id"),
                    {"id": str(row_id)},
                )
            for row_id in (org_a, org_b):
                cleanup.execute(
                    text("DELETE FROM clients WHERE id = :id"),
                    {"id": str(row_id)},
                )
            done.commit()
        except Exception:
            done.rollback()
            raise
        finally:
            cleanup.close()
            conn.close()


@pytest.fixture
def lims_app_client(migrated_engine):
    """Requests run as lims_app, so FORCE ROW LEVEL SECURITY applies."""

    def override_get_db():
        connection = migrated_engine.connect()
        transaction = connection.begin()
        Session = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
        session = Session()
        session.execute(text("SET ROLE lims_app"))
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
            connection.execute(text("RESET ROLE"))
            connection.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _study_names(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [row["name"] for row in response.json()["client_projects"]]


def _project_names(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [row["name"] for row in response.json()["projects"]]


class TestSystemClientShortcut:
    def test_client_role_on_system_client_is_not_lab_staff(self):
        assert (
            is_system_client_or_admin(_user("Client", SYSTEM_CLIENT_ID)) is False
        )

    def test_lab_roles_on_system_client_remain_lab_staff(self):
        for role_name in ("Administrator", "Lab Manager", "Lab Technician"):
            assert is_system_client_or_admin(_user(role_name, SYSTEM_CLIENT_ID)) is True
        assert (
            is_system_client_or_admin(_user("Administrator", uuid.uuid4())) is True
        )

    def test_validate_client_access_denies_other_org_for_portal_user_on_system(
        self, portal_world
    ):
        user = _user("Client", SYSTEM_CLIENT_ID)
        with pytest.raises(HTTPException) as caught:
            validate_client_access(user, portal_world["org_a"])
        assert caught.value.status_code == 403
        validate_client_access(_user("Lab Technician", SYSTEM_CLIENT_ID), portal_world["org_a"])
        validate_client_access(_user("Client", portal_world["org_b"]), portal_world["org_b"])

    def test_portal_user_on_system_client_cannot_list_other_studies(
        self, lims_app_client, portal_world
    ):
        headers = _headers(
            portal_world["portal_on_system"],
            portal_world["portal_on_system_username"],
            "Client",
        )
        listed = lims_app_client.get("/client-projects?page=1&size=100", headers=headers)
        names = _study_names(listed)
        assert portal_world["study_a_name"] not in names
        assert portal_world["study_a_description"] not in listed.text
        assert str(portal_world["org_a"]) not in listed.text

        filtered = lims_app_client.get(
            f"/client-projects?client_id={portal_world['org_a']}&page=1&size=100",
            headers=headers,
        )
        assert portal_world["study_a_name"] not in _study_names(filtered)
        assert portal_world["study_a_description"] not in filtered.text

    def test_portal_user_on_system_client_cannot_read_other_study_by_id(
        self, lims_app_client, portal_world
    ):
        headers = _headers(
            portal_world["portal_on_system"],
            portal_world["portal_on_system_username"],
            "Client",
        )
        response = lims_app_client.get(
            f"/client-projects/{portal_world['study_a']}",
            headers=headers,
        )
        assert response.status_code in (403, 404), response.text
        assert portal_world["study_a_name"] not in response.text
        assert portal_world["study_a_description"] not in response.text
        assert str(portal_world["org_a"]) not in response.text

    def test_customer_portal_user_still_reads_own_study(
        self, lims_app_client, portal_world
    ):
        headers = _headers(
            portal_world["portal_on_customer"],
            portal_world["portal_on_customer_username"],
            "Client",
        )
        listed = lims_app_client.get("/client-projects?page=1&size=100", headers=headers)
        names = _study_names(listed)
        assert portal_world["study_b_name"] in names
        assert portal_world["study_a_name"] not in names
        assert portal_world["study_a_description"] not in listed.text

        own = lims_app_client.get(
            f"/client-projects/{portal_world['study_b']}",
            headers=headers,
        )
        assert own.status_code == 200, own.text
        body = own.json()
        assert body["name"] == portal_world["study_b_name"]
        assert body["description"] == portal_world["study_b_description"]
        assert body["client_id"] == str(portal_world["org_b"])

        other = lims_app_client.get(
            f"/client-projects/{portal_world['study_a']}",
            headers=headers,
        )
        assert other.status_code in (403, 404), other.text
        assert portal_world["study_a_description"] not in other.text

    def test_lab_technician_on_system_client_still_reads_customer_studies(
        self, lims_app_client, portal_world
    ):
        headers = _headers(
            portal_world["lab_tech"],
            portal_world["lab_tech_username"],
            "Lab Technician",
        )
        listed = lims_app_client.get("/client-projects?page=1&size=100", headers=headers)
        names = _study_names(listed)
        assert portal_world["study_a_name"] in names
        assert portal_world["study_a_description"] in listed.text

        by_id = lims_app_client.get(
            f"/client-projects/{portal_world['study_a']}",
            headers=headers,
        )
        assert by_id.status_code == 200, by_id.text
        body = by_id.json()
        assert body["name"] == portal_world["study_a_name"]
        assert body["description"] == portal_world["study_a_description"]
        assert body["client_id"] == str(portal_world["org_a"])

    def test_portal_user_on_system_client_cannot_list_other_organizations(
        self, migrated_engine, portal_world
    ):
        with migrated_engine.connect() as conn:
            names = _visible(
                conn,
                portal_world["portal_on_system"],
                "SELECT name FROM clients WHERE active = true",
            )
        assert portal_world["org_a_name"] not in names
        assert portal_world["org_b_name"] not in names

    def test_lab_technician_still_lists_customer_organizations(
        self, migrated_engine, portal_world
    ):
        with migrated_engine.connect() as conn:
            names = _visible(
                conn,
                portal_world["lab_tech"],
                "SELECT name FROM clients WHERE active = true",
            )
        assert portal_world["org_a_name"] in names

    def test_has_project_access_denies_portal_user_on_system_client(
        self, migrated_engine, portal_world
    ):
        with migrated_engine.connect() as conn:
            granted = _visible(
                conn,
                portal_world["portal_on_system"],
                "SELECT has_project_access(CAST(:project_id AS uuid))",
                {"project_id": str(portal_world["project_a"])},
            )
        assert granted == [False]

    def test_has_project_access_keeps_lab_and_own_customer(
        self, migrated_engine, portal_world
    ):
        with migrated_engine.connect() as conn:
            lab = _visible(
                conn,
                portal_world["lab_tech"],
                "SELECT has_project_access(CAST(:project_id AS uuid))",
                {"project_id": str(portal_world["project_a"])},
            )
            # The customer portal user is not on org A, so this project stays hidden.
            customer = _visible(
                conn,
                portal_world["portal_on_customer"],
                "SELECT has_project_access(CAST(:project_id AS uuid))",
                {"project_id": str(portal_world["project_a"])},
            )
        assert lab == [True]
        assert customer == [False]

    def test_portal_user_on_system_client_cannot_list_other_projects(
        self, lims_app_client, portal_world
    ):
        headers = _headers(
            portal_world["portal_on_system"],
            portal_world["portal_on_system_username"],
            "Client",
        )
        listed = lims_app_client.get(
            f"/projects?client_id={portal_world['org_a']}&page=1&size=100",
            headers=headers,
        )
        assert portal_world["project_a_name"] not in _project_names(listed)
        assert portal_world["study_a_description"] not in listed.text
