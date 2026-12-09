"""Hidden batch names must not be distinguishable from unused names.

Batch names are unique for the whole database (``batches.name`` and
``idx_batches_name_unique``). ``batches_access`` returns a batch only when
the caller can reach a sample inside it. A lab manager who is not on the
system client, and who can update a batch through an assigned project, can
therefore rename it onto a name held by another organization's batch.

These tests call the routes that write a caller-supplied batch name, on a
session running as ``lims_app`` with row-level security:

- ``PATCH /batches/{id}`` (``batch:update``)
- ``POST /batches`` (``batch:manage``), with and without containers
- ``POST /batches/with-containers`` (``batch:manage``)

``PATCH`` fails while a hidden name returns a conflict and an unused name
is saved. A name the manager can already read still conflicts. The hidden
batch's id, description, and sample stay out of the manager's responses,
and that batch keeps its name.

``POST`` inserts the batch row before any container link. ``batches_access``
rejects that insert for a hidden name and an unused name alike, so those
calls do not reach the unique index. Their outcomes still have to match,
and a free name that does commit has to commit for the hidden name too.

A lookup of the rows the manager can already read, followed by the
database-wide unique index, still fails these tests: the hidden name and
the unused name have to commit to the same outcome.

Lab Technician holds the same ``batch:update`` and ``batch:manage`` grants
as Lab Manager, so the technician hits these same routes. Not probed here:
``PATCH /batches/{id}/status`` does not write ``name``, and a create that
omits ``name`` lets the server mint one.
"""
from __future__ import annotations

import json
import re
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.core.lab_time import publish_lab_zone
from app.core.security import create_access_token, get_password_hash
from app.database import get_db
from app.main import app
from models.lab_setting import LAB_SETTINGS_ID, LabSetting

# Obvious placeholder. Requests use a bearer token, not this value.
_PASSWORD_PLACEHOLDER = "placeholder"

_LAB_MANAGER_ROLE_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
_CLIENT_ROLE_ID = "dddddddd-dddd-dddd-dddd-dddddddddddd"

_HIDDEN_NAME = "HIDDEN-BATCH-ORACLE"
_VISIBLE_A = "VISIBLE-BATCH-A"
_VISIBLE_B = "VISIBLE-BATCH-B"
_UNUSED_NAME = "FRESH-UNUSED-BATCH"
_HIDDEN_DESCRIPTION = "hidden-batch-notes-not-for-manager"
_HIDDEN_SAMPLE = "hidden-batch-sample-not-for-manager"


def _auth(user_id, username: str, role_name: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": role_name,
            "permissions": [],
            "pwd_epoch": 0,
        }
    )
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


def _batch_rows(http: TestClient, headers: dict) -> list:
    rows = []
    page = 1
    while True:
        response = http.get(
            "/batches",
            params={"page": page, "size": 100},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        payload = response.json()
        rows.extend(payload["batches"])
        if page >= payload["pages"] or not payload["batches"]:
            break
        page += 1
    return rows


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


def _scalar(connection, sql: str, **params):
    return connection.execute(text(sql), params).scalar()


def _insert_user(connection, *, suffix: str, label: str, role_id: str, client_id, password_hash: str):
    user_id = uuid4()
    connection.execute(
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
            "name": f"{label} user {suffix}",
            "username": f"{label}-{suffix}",
            "email": f"{label}-{suffix}@example.com",
            "password_hash": password_hash,
            "role_id": role_id,
            "client_id": client_id,
        },
    )
    return user_id


def _insert_client(connection, *, suffix: str, label: str):
    client_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO clients (id, name, description, active, billing_info, created_at, modified_at)
            VALUES (:id, :name, '', true, '{}'::jsonb, NOW(), NOW())
            """
        ),
        {"id": client_id, "name": f"{label} tenant {suffix}"},
    )
    return client_id


def _insert_project(connection, *, name: str, client_id, user_id, status_id):
    project_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO projects (
                id, name, client_id, status, start_date, active, created_at, modified_at,
                created_by, modified_by
            )
            VALUES (
                :id, :name, :client_id, :status, DATE '2026-01-15', true, NOW(), NOW(),
                :user_id, :user_id
            )
            """
        ),
        {
            "id": project_id,
            "name": name,
            "client_id": client_id,
            "status": status_id,
            "user_id": user_id,
        },
    )
    return project_id


def _insert_sample_and_tube(
    connection,
    *,
    sample_name: str,
    tube_name: str,
    project_id,
    user_id,
    type_id,
    sample_type,
    sample_status,
    analysis_id,
):
    sample_id = uuid4()
    container_id = uuid4()
    test_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO samples (
                id, name, sample_type, status, project_id, active,
                created_at, modified_at, created_by, modified_by
            )
            VALUES (
                :id, :name, :sample_type, :status, :project_id, true,
                NOW(), NOW(), :user_id, :user_id
            )
            """
        ),
        {
            "id": sample_id,
            "name": sample_name,
            "sample_type": sample_type,
            "status": sample_status,
            "project_id": project_id,
            "user_id": user_id,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO containers (
                id, name, row, "column", type_id, active,
                created_at, modified_at, created_by, modified_by
            )
            VALUES (
                :id, :name, 1, 1, :type_id, true,
                NOW(), NOW(), :user_id, :user_id
            )
            """
        ),
        {
            "id": container_id,
            "name": tube_name,
            "type_id": type_id,
            "user_id": user_id,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO contents (container_id, sample_id)
            VALUES (:container_id, :sample_id)
            """
        ),
        {"container_id": container_id, "sample_id": sample_id},
    )
    connection.execute(
        text(
            """
            INSERT INTO tests (
                id, name, sample_id, analysis_id, status, active,
                created_at, modified_at, created_by, modified_by
            )
            VALUES (
                :id, :name, :sample_id, :analysis_id, :status, true,
                NOW(), NOW(), :user_id, :user_id
            )
            """
        ),
        {
            "id": test_id,
            "name": f"test-{tube_name}",
            "sample_id": sample_id,
            "analysis_id": analysis_id,
            "status": sample_status,
            "user_id": user_id,
        },
    )
    return sample_id, container_id


def _insert_batch(connection, *, name: str, description: str, status_id, user_id, container_id):
    batch_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO batches (
                id, name, description, status, active,
                created_at, modified_at, created_by, modified_by
            )
            VALUES (
                :id, :name, :description, :status, true,
                NOW(), NOW(), :user_id, :user_id
            )
            """
        ),
        {
            "id": batch_id,
            "name": name,
            "description": description,
            "status": status_id,
            "user_id": user_id,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO batch_containers (batch_id, container_id)
            VALUES (:batch_id, :container_id)
            """
        ),
        {"batch_id": batch_id, "container_id": container_id},
    )
    return batch_id


def _assign(connection, project_id, user_id) -> None:
    connection.execute(
        text(
            """
            INSERT INTO project_users (project_id, user_id)
            VALUES (:project_id, :user_id)
            """
        ),
        {"project_id": project_id, "user_id": user_id},
    )


@pytest.fixture
def name_oracle(migrated_engine):
    """Non-system lab manager with two batches, blind to another client's batch."""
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
    project_status = _scalar(
        connection,
        """
        SELECT id FROM list_entries
        WHERE list_id = '33333333-3333-3333-3333-333333333333' AND name = 'Active'
        """,
    )
    batch_status = _scalar(
        connection,
        """
        SELECT id FROM list_entries
        WHERE list_id = '44444444-4444-4444-4444-444444444444' AND name = 'Created'
        """,
    )
    sample_status = _scalar(
        connection,
        """
        SELECT id FROM list_entries
        WHERE list_id = '11111111-1111-1111-1111-111111111111' AND name = 'Received'
        """,
    )
    sample_type = _scalar(
        connection,
        """
        SELECT id FROM list_entries
        WHERE list_id = '55555555-5555-5555-5555-555555555555' AND name = 'Blood'
        """,
    )
    assert None not in (project_status, batch_status, sample_status, sample_type)

    password_hash = get_password_hash(_PASSWORD_PLACEHOLDER)
    attacker_client = _insert_client(connection, suffix=suffix, label="Attacker")
    victim_client = _insert_client(connection, suffix=suffix, label="Victim")
    manager_id = _insert_user(
        connection,
        suffix=suffix,
        label="batch-mgr",
        role_id=_LAB_MANAGER_ROLE_ID,
        client_id=attacker_client,
        password_hash=password_hash,
    )
    victim_id = _insert_user(
        connection,
        suffix=suffix,
        label="batch-victim",
        role_id=_CLIENT_ROLE_ID,
        client_id=victim_client,
        password_hash=password_hash,
    )
    type_id = uuid4()
    analysis_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO container_types (
                id, name, rows, columns, active, created_at, modified_at, created_by, modified_by
            )
            VALUES (:id, :name, 1, 1, true, NOW(), NOW(), :user_id, :user_id)
            """
        ),
        {"id": type_id, "name": f"tube-type-{suffix}", "user_id": manager_id},
    )
    connection.execute(
        text(
            """
            INSERT INTO analyses (
                id, name, active, created_at, modified_at, created_by, modified_by
            )
            VALUES (:id, :name, true, NOW(), NOW(), :user_id, :user_id)
            """
        ),
        {"id": analysis_id, "name": f"shared-assay-{suffix}", "user_id": manager_id},
    )

    chain = {
        "sample_type": sample_type,
        "sample_status": sample_status,
        "type_id": type_id,
        "analysis_id": analysis_id,
    }

    def _linked(owner_id, project_name: str, client_id, sample_name: str, tube_name: str):
        project_id = _insert_project(
            connection,
            name=project_name,
            client_id=client_id,
            user_id=owner_id,
            status_id=project_status,
        )
        sample_id, container_id = _insert_sample_and_tube(
            connection,
            sample_name=sample_name,
            tube_name=tube_name,
            project_id=project_id,
            user_id=owner_id,
            **chain,
        )
        return project_id, sample_id, container_id

    hidden_project, _hidden_sample, hidden_tube = _linked(
        victim_id,
        f"victim-study-{suffix}",
        victim_client,
        _HIDDEN_SAMPLE,
        f"victim-tube-{suffix}",
    )
    project_a, _, tube_a = _linked(
        manager_id,
        f"assigned-study-a-{suffix}",
        attacker_client,
        f"visible-sample-a-{suffix}",
        f"visible-tube-a-{suffix}",
    )
    project_b, _, tube_b = _linked(
        manager_id,
        f"assigned-study-b-{suffix}",
        attacker_client,
        f"visible-sample-b-{suffix}",
        f"visible-tube-b-{suffix}",
    )
    _, _, spare_plain = _linked(
        manager_id,
        f"assigned-study-plain-{suffix}",
        attacker_client,
        f"spare-plain-sample-{suffix}",
        f"spare-plain-tube-{suffix}",
    )
    _, _, spare_plain_unused = _linked(
        manager_id,
        f"assigned-study-plain-unused-{suffix}",
        attacker_client,
        f"spare-plain-unused-sample-{suffix}",
        f"spare-plain-unused-tube-{suffix}",
    )
    _, _, spare_containers = _linked(
        manager_id,
        f"assigned-study-grid-{suffix}",
        attacker_client,
        f"spare-grid-sample-{suffix}",
        f"spare-grid-tube-{suffix}",
    )
    _, _, spare_containers_unused = _linked(
        manager_id,
        f"assigned-study-grid-unused-{suffix}",
        attacker_client,
        f"spare-grid-unused-sample-{suffix}",
        f"spare-grid-unused-tube-{suffix}",
    )
    _, _, spare_with = _linked(
        manager_id,
        f"assigned-study-with-{suffix}",
        attacker_client,
        f"spare-with-sample-{suffix}",
        f"spare-with-tube-{suffix}",
    )
    _, _, spare_with_unused = _linked(
        manager_id,
        f"assigned-study-with-unused-{suffix}",
        attacker_client,
        f"spare-with-unused-sample-{suffix}",
        f"spare-with-unused-tube-{suffix}",
    )
    # Assign every attacker project, including the spares create attaches.
    # The manager must already be allowed to read those containers.
    for project_name_id in connection.execute(
        text(
            """
            SELECT id FROM projects
            WHERE client_id = :client_id AND created_by = :user_id
            """
        ),
        {"client_id": attacker_client, "user_id": manager_id},
    ):
        _assign(connection, project_name_id[0], manager_id)

    hidden_id = _insert_batch(
        connection,
        name=_HIDDEN_NAME,
        description=_HIDDEN_DESCRIPTION,
        status_id=batch_status,
        user_id=victim_id,
        container_id=hidden_tube,
    )
    visible_a = _insert_batch(
        connection,
        name=_VISIBLE_A,
        description="assigned batch A",
        status_id=batch_status,
        user_id=manager_id,
        container_id=tube_a,
    )
    visible_b = _insert_batch(
        connection,
        name=_VISIBLE_B,
        description="assigned batch B",
        status_id=batch_status,
        user_id=manager_id,
        container_id=tube_b,
    )

    zone = session.get(LabSetting, LAB_SETTINGS_ID)
    if zone is None:
        session.add(LabSetting(id=LAB_SETTINGS_ID, timezone="UTC"))
    else:
        zone.timezone = "UTC"
    session.flush()
    publish_lab_zone(session)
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
        # Roll back a failed statement so the next request is a new transaction,
        # the way a fresh session is in the running API.
        try:
            session.connection().execute(text("SET ROLE lims_app"))
            publish_lab_zone(session)
            yield session
        finally:
            session.rollback()

    app.dependency_overrides[get_db] = override_get_db
    http = TestClient(app, raise_server_exceptions=False)
    http.__enter__()
    world = {
        "http": http,
        "manager": _auth(manager_id, f"batch-mgr-{suffix}", "Lab Manager"),
        "victim": _auth(victim_id, f"batch-victim-{suffix}", "Client"),
        "batch_status": batch_status,
        "hidden_id": hidden_id,
        "visible_a": visible_a,
        "visible_b": visible_b,
        "spare_plain": spare_plain,
        "spare_plain_unused": spare_plain_unused,
        "spare_containers": spare_containers,
        "spare_containers_unused": spare_containers_unused,
        "spare_with": spare_with,
        "spare_with_unused": spare_with_unused,
        "hidden_project": hidden_project,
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


def _kept_hidden(world) -> None:
    http = world["http"]
    kept = http.get(f"/batches/{world['hidden_id']}", headers=world["victim"])
    assert kept.status_code == 200, kept.text
    assert kept.json()["name"] == _HIDDEN_NAME
    assert kept.json()["description"] == _HIDDEN_DESCRIPTION
    assert kept.json()["id"] == str(world["hidden_id"])


def _manager_ids_named(world, name: str) -> set:
    rows = _batch_rows(world["http"], world["manager"])
    return {row["id"] for row in rows if row["name"] == name}


def _same_outcome(hidden_response, unused_response, world) -> None:
    _assert_no_hidden_content(hidden_response, world)
    _assert_no_hidden_content(unused_response, world)
    assert _signature(hidden_response, _HIDDEN_NAME) == _signature(
        unused_response, _UNUSED_NAME
    ), (
        hidden_response.status_code,
        hidden_response.text,
        unused_response.status_code,
        unused_response.text,
    )


def test_other_organization_batch_is_hidden_from_lab_manager(name_oracle):
    """The manager cannot read the batch whose name the later probes guess."""
    http = name_oracle["http"]
    hidden = http.get(
        f"/batches/{name_oracle['hidden_id']}",
        headers=name_oracle["manager"],
    )
    assert hidden.status_code != 200, hidden.text
    _assert_no_hidden_content(hidden, name_oracle)
    assert _HIDDEN_NAME not in hidden.text

    visible = _batch_rows(http, name_oracle["manager"])
    visible_names = {row["name"] for row in visible}
    assert _HIDDEN_NAME not in visible_names
    assert str(name_oracle["hidden_id"]) not in {row["id"] for row in visible}
    assert _VISIBLE_A in visible_names
    assert _VISIBLE_B in visible_names

    victim = http.get(
        f"/batches/{name_oracle['hidden_id']}",
        headers=name_oracle["victim"],
    )
    assert victim.status_code == 200, victim.text
    assert victim.json()["name"] == _HIDDEN_NAME
    assert victim.json()["description"] == _HIDDEN_DESCRIPTION


def test_rename_hidden_batch_name_matches_unused_name(name_oracle):
    """Renaming onto another organization's name must look like an unused name."""
    http = name_oracle["http"]
    hidden_response = http.patch(
        f"/batches/{name_oracle['visible_a']}",
        json={"name": _HIDDEN_NAME},
        headers=name_oracle["manager"],
    )
    unused_response = http.patch(
        f"/batches/{name_oracle['visible_b']}",
        json={"name": _UNUSED_NAME},
        headers=name_oracle["manager"],
    )
    _same_outcome(hidden_response, unused_response, name_oracle)

    # An unused name is one the manager is allowed to save. The hidden name
    # has to follow that same outcome, including the row that was written.
    assert unused_response.status_code < 300, unused_response.text
    assert hidden_response.status_code < 300, hidden_response.text
    renamed = _batch_rows(http, name_oracle["manager"])
    by_id = {row["id"]: row["name"] for row in renamed}
    assert by_id[str(name_oracle["visible_b"])] == _UNUSED_NAME
    assert by_id[str(name_oracle["visible_a"])] == _HIDDEN_NAME
    assert str(name_oracle["hidden_id"]) not in by_id

    still_hidden = http.get(
        f"/batches/{name_oracle['hidden_id']}",
        headers=name_oracle["manager"],
    )
    assert still_hidden.status_code != 200, still_hidden.text
    _assert_no_hidden_content(still_hidden, name_oracle)
    _kept_hidden(name_oracle)


def _assert_create_pair(world, hidden_response, unused_response, unused_name: str) -> None:
    """A saved free name requires the hidden name to be saved on a new row."""
    _same_outcome(hidden_response, unused_response, world)
    created_unused = unused_response.status_code < 300
    created_hidden = hidden_response.status_code < 300
    assert created_hidden == created_unused
    if created_unused:
        assert unused_name in {
            row["name"] for row in _batch_rows(world["http"], world["manager"])
        }
        hidden_ids = _manager_ids_named(world, _HIDDEN_NAME)
        assert hidden_ids
        assert str(world["hidden_id"]) not in hidden_ids
    else:
        assert _manager_ids_named(world, unused_name) == set()
        assert _manager_ids_named(world, _HIDDEN_NAME) == set()
    _kept_hidden(world)


def test_create_hidden_batch_name_matches_unused_name(name_oracle):
    """POST /batches with only a name must not confirm another organization's batch."""
    http = name_oracle["http"]
    status_id = str(name_oracle["batch_status"])
    hidden_response = http.post(
        "/batches",
        json={"name": _HIDDEN_NAME, "status": status_id},
        headers=name_oracle["manager"],
    )
    unused_response = http.post(
        "/batches",
        json={"name": _UNUSED_NAME, "status": status_id},
        headers=name_oracle["manager"],
    )
    _assert_create_pair(name_oracle, hidden_response, unused_response, _UNUSED_NAME)


def test_create_with_container_ids_hidden_name_matches_unused_name(name_oracle):
    """POST /batches with a container the manager can read must not confirm a hidden name.

    This is the path that checks sample compatibility before the insert.
    """
    http = name_oracle["http"]
    status_id = str(name_oracle["batch_status"])

    def _create(name: str, container_id):
        return http.post(
            "/batches",
            json={
                "name": name,
                "status": status_id,
                "container_ids": [str(container_id)],
            },
            headers=name_oracle["manager"],
        )

    hidden_response = _create(_HIDDEN_NAME, name_oracle["spare_containers"])
    unused_response = _create(_UNUSED_NAME, name_oracle["spare_containers_unused"])
    _assert_create_pair(name_oracle, hidden_response, unused_response, _UNUSED_NAME)


def test_create_with_containers_hidden_name_matches_unused_name(name_oracle):
    """POST /batches/with-containers must not confirm a hidden batch name."""
    http = name_oracle["http"]
    status_id = str(name_oracle["batch_status"])

    def _create(name: str, container_id):
        return http.post(
            "/batches/with-containers",
            json={
                "name": name,
                "status": status_id,
                "containers": [{"container_id": str(container_id)}],
            },
            headers=name_oracle["manager"],
        )

    hidden_response = _create(_HIDDEN_NAME, name_oracle["spare_with"])
    unused_response = _create(_UNUSED_NAME, name_oracle["spare_with_unused"])
    _assert_create_pair(name_oracle, hidden_response, unused_response, _UNUSED_NAME)


def test_visible_batch_name_still_conflicts(name_oracle):
    """A name the manager can already read is still rejected, and nothing is renamed."""
    http = name_oracle["http"]
    response = http.patch(
        f"/batches/{name_oracle['visible_a']}",
        json={"name": _VISIBLE_B},
        headers=name_oracle["manager"],
    )
    assert response.status_code in (400, 409), response.text
    _assert_no_hidden_content(response, name_oracle)
    rows = _batch_rows(http, name_oracle["manager"])
    by_id = {row["id"]: row["name"] for row in rows}
    assert by_id[str(name_oracle["visible_a"])] == _VISIBLE_A
    assert by_id[str(name_oracle["visible_b"])] == _VISIBLE_B
    _kept_hidden(name_oracle)
