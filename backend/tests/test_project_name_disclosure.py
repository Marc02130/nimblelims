"""Hidden project names must not be distinguishable from unused names.

A lab manager who is not on the system client, and who is not assigned to a
project, cannot read that project. Project names are still unique per client
(``uq_projects_name_client``). Creating or renaming therefore looks the name
up only among visible rows, then saves it under the wider index.

These tests call ``POST /projects`` and ``PATCH /projects/{id}`` as that lab
manager, on a session running as ``lims_app`` with row-level security. Rename
fails while a hidden name returns a conflict and an unused name is saved.
Create is rejected for every new row by ``projects_access`` (the new id is
not in ``project_users``), so a hidden name and an unused name must stay the
same rejection and must not insert a row. A name the manager can already read
still conflicts. The hidden project's id, description, and sample stay out of
the response.

Accession and bulk accession are not probed. Those routes generate the
project name; the caller does not submit a guessed study name.
``client_projects`` is not probed. Its policy shows every row for the
caller's client, which is the same set as ``uq_client_projects_name_client``.
"""
from __future__ import annotations

import json
import re
from datetime import date
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.core.lab_time import publish_lab_zone
from app.core.security import create_access_token, get_password_hash
from app.database import get_db
from app.main import app
from models.client import Client
from models.lab_setting import LAB_SETTINGS_ID, LabSetting
from models.project import Project, ProjectUser
from models.sample import Sample
from models.user import User

# Obvious placeholder. Requests use a bearer token, not this value.
_PASSWORD_PLACEHOLDER = "placeholder"

_LAB_MANAGER_ROLE_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
_CLIENT_ROLE_ID = "dddddddd-dddd-dddd-dddd-dddddddddddd"

_HIDDEN_NAME = "HIDDEN-STUDY-ORACLE"
_ASSIGNED_A = "VISIBLE-ASSIGNED-A"
_ASSIGNED_B = "VISIBLE-ASSIGNED-B"
_UNUSED_NAME = "FRESH-UNUSED-STUDY"
_HIDDEN_DESCRIPTION = "hidden-study-notes-not-for-manager"
_HIDDEN_SAMPLE = "hidden-sample-not-for-manager"


def _token(user: User, role_name: str) -> str:
    return create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": [],
            "pwd_epoch": 0,
        }
    )


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _signature(response, *own_inputs: str) -> tuple:
    """Status plus error detail. A success body is not part of the signature.

    The caller's own submitted name is replaced so an error that only echoes
    that input is not treated as a different outcome.
    """
    try:
        payload = response.json()
    except Exception:
        detail = response.text
        status_code = response.status_code
    else:
        status_code = response.status_code
        detail = payload.get("detail") if isinstance(payload, dict) else payload
        if isinstance(detail, (dict, list)):
            detail = json.dumps(detail, sort_keys=True)
    if isinstance(detail, str):
        for own_input in own_inputs:
            detail = detail.replace(own_input, "<name>")
        detail = re.sub(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            "<id>",
            detail,
        )
        detail = re.sub(r"datetime\.datetime\([^)]*\)", "<time>", detail)
    return (status_code, detail)


def _assert_no_hidden_content(response, world: dict) -> None:
    body = response.text
    assert str(world["hidden_id"]) not in body
    assert _HIDDEN_DESCRIPTION not in body
    assert _HIDDEN_SAMPLE not in body


def _project_names(http: TestClient, headers: dict, client_id) -> dict:
    response = http.get(
        "/projects",
        params={"client_id": str(client_id), "size": 100},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    rows = response.json()["projects"]
    return {row["name"]: row["id"] for row in rows}


def _grant_runtime_role(connection) -> None:
    """Match ``ensure_lims_app_role`` after migrations: DML on every table, then append-only revokes."""
    from db.append_only_tables import APPEND_ONLY_REVOKES

    connection.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
    connection.execute(
        text(
            "GRANT SELECT, INSERT, UPDATE, DELETE "
            "ON ALL TABLES IN SCHEMA public TO lims_app"
        )
    )
    connection.execute(
        text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lims_app")
    )
    connection.execute(text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app"))
    existing = {
        row[0]
        for row in connection.execute(
            text(
                "SELECT tablename FROM pg_catalog.pg_tables "
                "WHERE schemaname = 'public'"
            )
        )
    }
    for table, privileges in APPEND_ONLY_REVOKES.items():
        if table not in existing:
            continue
        for privilege in sorted(privileges):
            connection.execute(
                text(f"REVOKE {privilege} ON TABLE {table} FROM lims_app")
            )


def _attach_rls_reapply(session_factory) -> None:
    """Match SessionLocal.after_begin so a commit keeps the caller's RLS context."""

    @event.listens_for(session_factory, "after_begin")
    def _reapply(session, _transaction, connection):
        user_id = session.info.get("rls_user_id")
        if user_id:
            connection.execute(
                text("SELECT set_config('app.current_user_id', :v, true)"),
                {"v": str(user_id)},
            )
        client_id = session.info.get("rls_client_id")
        if client_id:
            connection.execute(
                text("SELECT set_config('app.client_id', :v, true)"),
                {"v": str(client_id)},
            )


@pytest.fixture
def name_oracle(migrated_engine):
    """Non-system lab manager assigned to two projects, blind to a third."""
    connection = migrated_engine.connect()
    transaction = connection.begin()
    session_factory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=connection,
        join_transaction_mode="create_savepoint",
    )
    _attach_rls_reapply(session_factory)
    session = session_factory()

    suffix = uuid4().hex[:8]
    status_id = session.execute(text("SELECT id FROM list_entries LIMIT 1")).scalar_one()
    client = Client(
        name=f"Oracle Tenant {suffix}",
        billing_info={},
        active=True,
    )
    session.add(client)
    session.flush()

    password_hash = get_password_hash(_PASSWORD_PLACEHOLDER)
    manager = User(
        name=f"Oracle Manager {suffix}",
        username=f"oracle-mgr-{suffix}",
        email=f"oracle-mgr-{suffix}@example.com",
        password_hash=password_hash,
        role_id=_LAB_MANAGER_ROLE_ID,
        client_id=client.id,
        active=True,
        must_change_password=False,
        password_epoch=0,
    )
    reader = User(
        name=f"Oracle Reader {suffix}",
        username=f"oracle-reader-{suffix}",
        email=f"oracle-reader-{suffix}@example.com",
        password_hash=password_hash,
        role_id=_CLIENT_ROLE_ID,
        client_id=client.id,
        active=True,
        must_change_password=False,
        password_epoch=0,
    )
    session.add_all([manager, reader])
    session.flush()

    def _project(name: str, description: str | None) -> Project:
        row = Project(
            name=name,
            description=description,
            start_date=date(2026, 1, 15),
            client_id=client.id,
            status=status_id,
            active=True,
            created_by=reader.id,
            modified_by=reader.id,
        )
        session.add(row)
        session.flush()
        return row

    hidden = _project(_HIDDEN_NAME, _HIDDEN_DESCRIPTION)
    assigned_a = _project(_ASSIGNED_A, "assigned project A")
    assigned_b = _project(_ASSIGNED_B, "assigned project B")
    session.add_all(
        [
            ProjectUser(project_id=assigned_a.id, user_id=manager.id),
            ProjectUser(project_id=assigned_b.id, user_id=manager.id),
        ]
    )
    session.add(
        Sample(
            name=_HIDDEN_SAMPLE,
            project_id=hidden.id,
            sample_type=status_id,
            status=status_id,
            active=True,
            created_by=reader.id,
            modified_by=reader.id,
        )
    )
    session.flush()

    zone = session.get(LabSetting, LAB_SETTINGS_ID)
    if zone is None:
        session.add(LabSetting(id=LAB_SETTINGS_ID, timezone="UTC"))
    else:
        zone.timezone = "UTC"
    session.flush()
    publish_lab_zone(session)
    manager_username = manager.username
    reader_username = reader.username
    manager_id = manager.id
    reader_id = reader.id
    client_id = client.id
    hidden_id = hidden.id
    assigned_a_id = assigned_a.id
    assigned_b_id = assigned_b.id
    # Release the seed savepoint. A later request rollback must not delete these rows.
    session.commit()

    _grant_runtime_role(connection)
    session.connection().execute(text("SET ROLE lims_app"))
    role = session.execute(
        text(
            "SELECT current_user, rolsuper, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user"
        )
    ).one()
    assert role[0] == "lims_app"
    assert role[1] is False
    assert role[2] is False
    session.expire_all()

    def override_get_db():
        # The API connects as lims_app. Re-apply it per request: a rolled-back
        # SET ROLE inside the fixture transaction would otherwise restore the
        # superuser, and the next probe would skip row-level security.
        session.connection().execute(text("SET ROLE lims_app"))
        publish_lab_zone(session)
        yield session

    app.dependency_overrides[get_db] = override_get_db
    http = TestClient(app)
    http.__enter__()
    world = {
        "http": http,
        "manager": _auth(
            create_access_token(
                {
                    "sub": str(manager_id),
                    "username": manager_username,
                    "role": "Lab Manager",
                    "permissions": [],
                    "pwd_epoch": 0,
                }
            )
        ),
        "reader": _auth(
            create_access_token(
                {
                    "sub": str(reader_id),
                    "username": reader_username,
                    "role": "Client",
                    "permissions": [],
                    "pwd_epoch": 0,
                }
            )
        ),
        "client_id": client_id,
        "status_id": status_id,
        "hidden_id": hidden_id,
        "assigned_a": assigned_a_id,
        "assigned_b": assigned_b_id,
    }
    try:
        yield world
    finally:
        http.__exit__(None, None, None)
        app.dependency_overrides.clear()
        session.close()
        connection.execute(text("RESET ROLE"))
        transaction.rollback()
        connection.close()


def test_unassigned_project_is_hidden_from_lab_manager(name_oracle):
    """The manager cannot read the project whose name the later probes guess."""
    http = name_oracle["http"]
    hidden = http.get(
        f"/projects/{name_oracle['hidden_id']}",
        headers=name_oracle["manager"],
    )
    assert hidden.status_code == 404, hidden.text
    _assert_no_hidden_content(hidden, name_oracle)

    visible = _project_names(http, name_oracle["manager"], name_oracle["client_id"])
    assert _HIDDEN_NAME not in visible
    assert str(name_oracle["hidden_id"]) not in visible.values()

    samples = http.get(
        "/samples",
        params={"project_id": str(name_oracle["hidden_id"]), "size": 100},
        headers=name_oracle["manager"],
    )
    assert samples.status_code == 200, samples.text
    assert samples.json()["samples"] == []
    assert _HIDDEN_SAMPLE not in samples.text

    reader = http.get(
        f"/projects/{name_oracle['hidden_id']}",
        headers=name_oracle["reader"],
    )
    assert reader.status_code == 200, reader.text
    assert reader.json()["name"] == _HIDDEN_NAME
    assert reader.json()["description"] == _HIDDEN_DESCRIPTION

    reader_samples = http.get(
        "/samples",
        params={"project_id": str(name_oracle["hidden_id"]), "size": 100},
        headers=name_oracle["reader"],
    )
    assert reader_samples.status_code == 200, reader_samples.text
    assert _HIDDEN_SAMPLE in {row["name"] for row in reader_samples.json()["samples"]}


def test_rename_hidden_name_matches_unused_name(name_oracle):
    """Renaming onto a hidden name must look like renaming onto an unused name."""
    http = name_oracle["http"]
    hidden_response = http.patch(
        f"/projects/{name_oracle['assigned_a']}",
        json={"name": _HIDDEN_NAME},
        headers=name_oracle["manager"],
    )
    unused_response = http.patch(
        f"/projects/{name_oracle['assigned_b']}",
        json={"name": _UNUSED_NAME},
        headers=name_oracle["manager"],
    )
    _assert_no_hidden_content(hidden_response, name_oracle)
    _assert_no_hidden_content(unused_response, name_oracle)
    assert _signature(hidden_response, _HIDDEN_NAME) == _signature(
        unused_response, _UNUSED_NAME
    ), (
        hidden_response.status_code,
        hidden_response.text,
        unused_response.status_code,
        unused_response.text,
    )

    # An unused name is one the manager is allowed to save. The hidden name
    # has to follow that same outcome, including the row that was written.
    assert unused_response.status_code < 300, unused_response.text
    renamed = _project_names(http, name_oracle["manager"], name_oracle["client_id"])
    assert renamed[_UNUSED_NAME] == str(name_oracle["assigned_b"])
    assert renamed[_HIDDEN_NAME] == str(name_oracle["assigned_a"])

    still_hidden = http.get(
        f"/projects/{name_oracle['hidden_id']}",
        headers=name_oracle["manager"],
    )
    assert still_hidden.status_code == 404, still_hidden.text
    kept = http.get(
        f"/projects/{name_oracle['hidden_id']}",
        headers=name_oracle["reader"],
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["name"] == _HIDDEN_NAME
    assert kept.json()["description"] == _HIDDEN_DESCRIPTION
    assert str(name_oracle["hidden_id"]) not in set(renamed.values())


def test_create_hidden_name_matches_unused_name(name_oracle):
    """Creating a project with a hidden name must look like creating an unused one."""
    http = name_oracle["http"]

    def _create(name: str):
        return http.post(
            "/projects",
            json={
                "name": name,
                "start_date": "2026-01-15T00:00:00",
                "client_id": str(name_oracle["client_id"]),
                "status": str(name_oracle["status_id"]),
            },
            headers=name_oracle["manager"],
        )

    hidden_response = _create(_HIDDEN_NAME)
    unused_response = _create(_UNUSED_NAME)
    _assert_no_hidden_content(hidden_response, name_oracle)
    _assert_no_hidden_content(unused_response, name_oracle)
    assert _signature(hidden_response, _HIDDEN_NAME) == _signature(
        unused_response, _UNUSED_NAME
    ), (
        hidden_response.status_code,
        hidden_response.text,
        unused_response.status_code,
        unused_response.text,
    )

    reader_rows = http.get(
        "/projects",
        params={"client_id": str(name_oracle["client_id"]), "size": 100},
        headers=name_oracle["reader"],
    )
    assert reader_rows.status_code == 200, reader_rows.text
    rows = reader_rows.json()["projects"]
    hidden_copies = [
        row
        for row in rows
        if row["name"] == _HIDDEN_NAME and row["id"] != str(name_oracle["hidden_id"])
    ]
    unused_copies = [row for row in rows if row["name"] == _UNUSED_NAME]
    assert (len(hidden_copies) > 0) == (len(unused_copies) > 0)
    assert (hidden_response.status_code < 300) == (len(hidden_copies) > 0)

    kept = http.get(
        f"/projects/{name_oracle['hidden_id']}",
        headers=name_oracle["reader"],
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["description"] == _HIDDEN_DESCRIPTION


def test_visible_project_name_still_conflicts(name_oracle):
    """A name the manager can already read is still rejected, and nothing is renamed."""
    http = name_oracle["http"]
    response = http.patch(
        f"/projects/{name_oracle['assigned_a']}",
        json={"name": _ASSIGNED_B},
        headers=name_oracle["manager"],
    )
    assert response.status_code in (400, 409), response.text
    _assert_no_hidden_content(response, name_oracle)
    visible = _project_names(http, name_oracle["manager"], name_oracle["client_id"])
    assert visible[_ASSIGNED_A] == str(name_oracle["assigned_a"])
    assert visible[_ASSIGNED_B] == str(name_oracle["assigned_b"])
