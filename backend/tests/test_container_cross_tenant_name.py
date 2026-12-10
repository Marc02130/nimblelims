"""Cross-tenant container names must not confirm or reserve a hidden name.

A lab technician or lab manager outside the system client, with sample create,
submits a container name that another client already stored. Row-level security
hides that row. The save still hits the database-wide unique index on
``containers.name``. These tests state the safe behavior: that name is saved
for the caller, the same way an unused name is, and the other client's row is
left in place. A name already stored for the caller's own client is still
refused, including a name on a project the caller cannot read.

The other client's row is committed before the request. A fix that only runs
the same visibility query again still misses that row and still hits the
global index, so these tests still fail.

Not covered here:
- Aliquot plan execute (``AliquotPlanService._execute_transfer`` writes
  ``dest_container_name`` onto a new container and re-raises IntegrityError).
- Batch QC vessels. The name is ``QC-{batch.name}-{n}``; the caller submits
  the batch name, not the container name.
- ``POST /containers`` with the name omitted. The server mints that name.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.core.lab_time import remember_lab_zone
from app.core.security import create_access_token, get_password_hash
from app.database import get_db
from app.main import app

LAB_SETTINGS_ID = "b1a16ae0-0000-4000-8000-000000000001"
SYSTEM_CLIENT_ID = "00000000-0000-0000-0000-000000000001"
TECH_ROLE = "Lab Technician"
MANAGER_ROLE = "Lab Manager"


def _headers(user_id, username: str, role: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": role,
            "permissions": [],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _super(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        return conn.execute(text(sql), params or {}).scalar()


def _one(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        return conn.execute(text(sql), params or {}).mappings().first()


def _named(engine, name: str) -> int:
    return int(
        _super(
            engine,
            "SELECT count(*) FROM containers WHERE name = :n",
            {"n": name},
        )
        or 0
    )


def _visible(engine, user_id, name: str) -> int:
    with engine.connect() as conn:
        started = conn.begin()
        try:
            conn.execute(text("SET ROLE lims_app"))
            conn.execute(
                text("SELECT set_config('app.current_user_id', :u, true)"),
                {"u": str(user_id)},
            )
            found = conn.execute(
                text("SELECT count(*) FROM containers WHERE name = :n"),
                {"n": name},
            ).scalar()
        finally:
            started.rollback()
            conn.execute(text("RESET ROLE"))
    return int(found or 0)


def _post_container(client, headers, world, name: str):
    return client.post(
        "/containers",
        json={
            "name": name,
            "type_id": world["tube"],
            "row": 1,
            "column": 1,
        },
        headers=headers,
    )


def _patch_name(client, headers, container_id: str, name: str):
    return client.patch(
        f"/containers/{container_id}",
        json={"name": name},
        headers=headers,
    )


def _receive(client, headers, world, barcode: str, *, additional=None):
    payload = {
        "container_barcode": barcode,
        "sample_type": world["sample_type"],
        "project_id": world["attacker_project"],
        "container_type_id": world["tube"],
        "client_sample_id": f"sponsor-{uuid4().hex[:12]}",
    }
    if additional:
        payload["additional_container_barcodes"] = list(additional)
    return client.post("/samples/receive", json=payload, headers=headers)


def _bulk(client, headers, world, barcode: str):
    return client.post(
        "/samples/bulk-accession",
        json={
            "due_date": "2020-02-01T00:00:00",
            "received_date": "2020-01-15T00:00:00",
            "sample_type": world["sample_type"],
            "matrix": world["matrix"],
            "client_id": world["attacker_client"],
            "project_id": world["attacker_project"],
            "container_type_id": world["tube"],
            "assigned_tests": [],
            "uniques": [
                {
                    "name": f"Bulk {uuid4().hex[:12]}",
                    "client_sample_id": f"sponsor-{uuid4().hex[:12]}",
                    "container_name": barcode,
                }
            ],
        },
        headers=headers,
    )


def _no_foreign_notes(response, world) -> None:
    body = response.text
    assert world["hidden_description"] not in body
    assert world["colleague_description"] not in body
    assert world["hidden_container"] not in body
    assert world["colleague_container"] not in body


def _victim_intact(engine, world) -> None:
    row = _one(
        engine,
        """
        SELECT id::text AS id, name, description, created_by::text AS created_by
        FROM containers WHERE id = CAST(:id AS uuid)
        """,
        {"id": world["hidden_container"]},
    )
    assert row is not None
    assert row["id"] == world["hidden_container"]
    assert row["name"] == world["hidden_name"]
    assert row["description"] == world["hidden_description"]
    assert row["created_by"] == world["victim_user"]


def _colleague_intact(engine, world) -> None:
    row = _one(
        engine,
        """
        SELECT id::text AS id, name, description, created_by::text AS created_by
        FROM containers WHERE id = CAST(:id AS uuid)
        """,
        {"id": world["colleague_container"]},
    )
    assert row is not None
    assert row["name"] == world["colleague_name"]
    assert row["description"] == world["colleague_description"]
    assert row["created_by"] == world["colleague"]


def _assert_created_for_caller(response, world, caller_id: str, name: str) -> str:
    # POST /containers has no 201 status_code; a saved row is 200.
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == name
    assert body["id"] not in (world["hidden_container"], world["colleague_container"])
    assert body["created_by"] == caller_id
    _no_foreign_notes(response, world)
    return str(body["id"])


@pytest.fixture
def name_world(migrated_engine):
    """Two clients, a non-system lab tech and lab manager, and hidden tubes."""
    tag = uuid4().hex[:10]
    ids = {
        "attacker_client": str(uuid4()),
        "victim_client": str(uuid4()),
        "attacker": str(uuid4()),
        "manager": str(uuid4()),
        "colleague": str(uuid4()),
        "victim_user": str(uuid4()),
        "attacker_project": str(uuid4()),
        "colleague_project": str(uuid4()),
        "victim_project": str(uuid4()),
        "tube": str(uuid4()),
        "hidden_sample": str(uuid4()),
        "hidden_container": str(uuid4()),
        "colleague_sample": str(uuid4()),
        "colleague_container": str(uuid4()),
        "mine_sample": str(uuid4()),
        "mine_container": str(uuid4()),
        "hidden_name": f"tube-{tag}-hidden",
        "colleague_name": f"tube-{tag}-colleague",
        "mine_name": f"tube-{tag}-mine",
        "hidden_description": f"hidden-notes-{tag}",
        "colleague_description": f"colleague-notes-{tag}",
        "attacker_username": f"ctn_tech_{tag}",
        "manager_username": f"ctn_mgr_{tag}",
        "colleague_username": f"ctn_peer_{tag}",
        "tag": tag,
    }
    password_hash = get_password_hash("placeholder")
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE "
                "ON ALL TABLES IN SCHEMA public TO lims_app"
            )
        )
        conn.execute(
            text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lims_app")
        )
        conn.execute(text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "UPDATE lab_settings SET timezone = 'UTC' WHERE id = CAST(:id AS uuid)"
            ),
            {"id": LAB_SETTINGS_ID},
        )
        sample_type = conn.execute(
            text(
                """
                SELECT le.id::text FROM list_entries le
                JOIN lists l ON l.id = le.list_id
                WHERE l.name IN ('Sample Types', 'sample_types') AND le.name = 'Blood'
                """
            )
        ).scalar()
        matrix = conn.execute(
            text(
                """
                SELECT le.id::text FROM list_entries le
                JOIN lists l ON l.id = le.list_id
                WHERE l.name IN ('Matrix Types', 'matrix_types') AND le.name = 'Soil'
                """
            )
        ).scalar()
        status_id = conn.execute(
            text(
                """
                SELECT le.id::text FROM list_entries le
                JOIN lists l ON l.id = le.list_id
                WHERE l.name IN ('Sample Status', 'sample_status')
                  AND le.name = 'Available for Testing'
                """
            )
        ).scalar()
        project_status = conn.execute(
            text(
                """
                SELECT le.id::text FROM list_entries le
                JOIN lists l ON l.id = le.list_id
                WHERE l.name IN ('Project Status', 'project_status') AND le.name = 'Active'
                """
            )
        ).scalar()
        tech_role = conn.execute(
            text("SELECT id::text FROM roles WHERE name = :n"),
            {"n": TECH_ROLE},
        ).scalar()
        manager_role = conn.execute(
            text("SELECT id::text FROM roles WHERE name = :n"),
            {"n": MANAGER_ROLE},
        ).scalar()
        assert sample_type and matrix and status_id and project_status
        assert tech_role and manager_role
        ids.update(
            {
                "sample_type": sample_type,
                "matrix": matrix,
                "status": status_id,
                "project_status": project_status,
                "tech_role": tech_role,
                "manager_role": manager_role,
            }
        )
        for key, name, abbr in (
            ("attacker_client", f"Ctn Attacker {tag}", f"CA{tag[:6]}"),
            ("victim_client", f"Ctn Victim {tag}", f"CV{tag[:6]}"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO clients (id, name, description, active, billing_info, abbreviation)
                    VALUES (CAST(:id AS uuid), :name, '', true, '{}'::jsonb, :abbr)
                    """
                ),
                {"id": ids[key], "name": name, "abbr": abbr},
            )
        for key, username, client_key, role_key in (
            ("attacker", ids["attacker_username"], "attacker_client", "tech_role"),
            ("manager", ids["manager_username"], "attacker_client", "manager_role"),
            ("colleague", ids["colleague_username"], "attacker_client", "tech_role"),
            ("victim_user", f"ctn_victim_{tag}", "victim_client", "tech_role"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO users (
                        id, name, username, email, password_hash, role_id, client_id,
                        active, must_change_password, password_epoch
                    )
                    VALUES (
                        CAST(:id AS uuid), :name, :username, :email, :pw,
                        CAST(:role AS uuid), CAST(:client AS uuid),
                        true, false, 0
                    )
                    """
                ),
                {
                    "id": ids[key],
                    "name": username,
                    "username": username,
                    "email": f"{username}@example.test",
                    "pw": password_hash,
                    "role": ids[role_key],
                    "client": ids[client_key],
                },
            )
        for key, client_key, name in (
            ("attacker_project", "attacker_client", f"Ctn Attacker Project {tag}"),
            ("colleague_project", "attacker_client", f"Ctn Colleague Project {tag}"),
            ("victim_project", "victim_client", f"Ctn Victim Project {tag}"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO projects (
                        id, name, description, active, client_id, status, start_date,
                        custom_attributes
                    )
                    VALUES (
                        CAST(:id AS uuid), :name, '', true, CAST(:client AS uuid),
                        CAST(:status AS uuid), CURRENT_DATE, '{}'::jsonb
                    )
                    """
                ),
                {
                    "id": ids[key],
                    "name": name,
                    "client": ids[client_key],
                    "status": project_status,
                },
            )
        for project_key, user_key in (
            ("attacker_project", "attacker"),
            ("attacker_project", "manager"),
            ("colleague_project", "colleague"),
            ("victim_project", "victim_user"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO project_users (project_id, user_id, granted_at)
                    VALUES (CAST(:p AS uuid), CAST(:u AS uuid), NOW())
                    """
                ),
                {"p": ids[project_key], "u": ids[user_key]},
            )
        conn.execute(
            text(
                """
                INSERT INTO container_types (
                    id, name, description, active, capacity, material, rows, columns
                )
                VALUES (
                    CAST(:id AS uuid), :name, '', true, 5, 'plastic', 1, 1
                )
                """
            ),
            {"id": ids["tube"], "name": f"Ctn Tube {tag}"},
        )
        vessels = (
            (
                "hidden_sample",
                "hidden_container",
                "victim_project",
                "victim_user",
                ids["hidden_name"],
                ids["hidden_description"],
            ),
            (
                "colleague_sample",
                "colleague_container",
                "colleague_project",
                "colleague",
                ids["colleague_name"],
                ids["colleague_description"],
            ),
            (
                "mine_sample",
                "mine_container",
                "attacker_project",
                "attacker",
                ids["mine_name"],
                "",
            ),
        )
        for sample_key, container_key, project_key, owner_key, barcode, notes in vessels:
            conn.execute(
                text(
                    """
                    INSERT INTO samples (
                        id, name, description, active, sample_type, status, matrix,
                        project_id, created_by, modified_by, custom_attributes
                    )
                    VALUES (
                        CAST(:id AS uuid), :name, '', true,
                        CAST(:stype AS uuid), CAST(:status AS uuid), CAST(:matrix AS uuid),
                        CAST(:project AS uuid), CAST(:owner AS uuid), CAST(:owner AS uuid),
                        '{}'::jsonb
                    )
                    """
                ),
                {
                    "id": ids[sample_key],
                    "name": f"Ctn Sample {sample_key} {tag}",
                    "stype": sample_type,
                    "status": status_id,
                    "matrix": matrix,
                    "project": ids[project_key],
                    "owner": ids[owner_key],
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO containers (
                        id, name, description, active, row, "column", type_id,
                        created_by, modified_by
                    )
                    VALUES (
                        CAST(:id AS uuid), :name, :notes, true, 1, 1,
                        CAST(:tube AS uuid), CAST(:owner AS uuid), CAST(:owner AS uuid)
                    )
                    """
                ),
                {
                    "id": ids[container_key],
                    "name": barcode,
                    "notes": notes,
                    "tube": ids["tube"],
                    "owner": ids[owner_key],
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO contents (container_id, sample_id)
                    VALUES (CAST(:c AS uuid), CAST(:s AS uuid))
                    """
                ),
                {"c": ids[container_key], "s": ids[sample_key]},
            )
    remember_lab_zone("UTC")
    yield ids
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        scope = {
            "p1": ids["attacker_project"],
            "p2": ids["colleague_project"],
            "p3": ids["victim_project"],
            "prefix": f"%{tag}%",
            "tube": ids["tube"],
            "u1": ids["attacker"],
            "u2": ids["manager"],
            "u3": ids["colleague"],
            "u4": ids["victim_user"],
            "c1": ids["attacker_client"],
            "c2": ids["victim_client"],
        }
        projects = "CAST(:p1 AS uuid), CAST(:p2 AS uuid), CAST(:p3 AS uuid)"
        conn.execute(
            text(
                f"""
                DELETE FROM contents
                WHERE sample_id IN (SELECT id FROM samples WHERE project_id IN ({projects}))
                   OR container_id IN (SELECT id FROM containers WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(
            text(
                f"""
                DELETE FROM tests
                WHERE sample_id IN (SELECT id FROM samples WHERE project_id IN ({projects}))
                """
            ),
            scope,
        )
        conn.execute(text("DELETE FROM containers WHERE name LIKE :prefix"), scope)
        conn.execute(text(f"DELETE FROM samples WHERE project_id IN ({projects})"), scope)
        conn.execute(
            text(f"DELETE FROM project_users WHERE project_id IN ({projects})"),
            scope,
        )
        conn.execute(text(f"DELETE FROM projects WHERE id IN ({projects})"), scope)
        conn.execute(
            text("DELETE FROM container_types WHERE id = CAST(:tube AS uuid)"),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM users
                WHERE id IN (
                    CAST(:u1 AS uuid), CAST(:u2 AS uuid),
                    CAST(:u3 AS uuid), CAST(:u4 AS uuid)
                )
                """
            ),
            scope,
        )
        conn.execute(
            text(
                "DELETE FROM clients WHERE id IN (CAST(:c1 AS uuid), CAST(:c2 AS uuid))"
            ),
            scope,
        )


@pytest.fixture
def lims_app_client(migrated_engine):
    """HTTP calls run as lims_app, the role the API uses, so RLS is enforced."""
    remember_lab_zone("UTC")

    def _apply_rls(session, _transaction, connection):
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

    def override_get_db():
        from app.core.lab_time import publish_lab_zone

        connection = migrated_engine.connect()
        transaction = connection.begin()
        session_factory = sessionmaker(
            bind=connection,
            join_transaction_mode="create_savepoint",
        )
        event.listen(session_factory, "after_begin", _apply_rls)
        session = session_factory()
        session.execute(text("SET ROLE lims_app"))
        publish_lab_zone(session)
        try:
            yield session
        finally:
            session.close()
            event.remove(session_factory, "after_begin", _apply_rls)
            try:
                transaction.commit()
            except Exception:
                transaction.rollback()
            connection.execute(text("RESET ROLE"))
            connection.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _tech(world):
    return _headers(world["attacker"], world["attacker_username"], TECH_ROLE)


def _manager(world):
    return _headers(world["manager"], world["manager_username"], MANAGER_ROLE)


def test_hidden_container_is_not_readable(lims_app_client, name_world, migrated_engine):
    """The caller cannot already read the other client's tube."""
    assert _visible(migrated_engine, name_world["attacker"], name_world["hidden_name"]) == 0
    assert _named(migrated_engine, name_world["hidden_name"]) == 1
    response = lims_app_client.get(
        f"/containers/{name_world['hidden_container']}",
        headers=_tech(name_world),
    )
    assert response.status_code == 404, response.text
    _no_foreign_notes(response, name_world)
    assert name_world["hidden_name"] not in response.text


def test_create_unused_name_is_saved(lims_app_client, name_world, migrated_engine):
    fresh = f"tube-{name_world['tag']}-fresh"
    response = _post_container(lims_app_client, _tech(name_world), name_world, fresh)
    created = _assert_created_for_caller(response, name_world, name_world["attacker"], fresh)
    assert _named(migrated_engine, fresh) == 1
    assert _visible(migrated_engine, name_world["attacker"], fresh) == 1
    owner = _one(
        migrated_engine,
        "SELECT created_by::text AS created_by FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": created},
    )
    assert owner["created_by"] == name_world["attacker"]


def test_create_other_client_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    """Another client's tube name is saved, and does not replace that tube."""
    assert _visible(migrated_engine, name_world["attacker"], name_world["hidden_name"]) == 0
    fresh = f"tube-{name_world['tag']}-fresh-create"
    unused = _post_container(lims_app_client, _tech(name_world), name_world, fresh)
    hidden = _post_container(
        lims_app_client, _tech(name_world), name_world, name_world["hidden_name"]
    )
    assert unused.status_code == 200, unused.text
    _assert_created_for_caller(
        hidden, name_world, name_world["attacker"], name_world["hidden_name"]
    )
    assert hidden.status_code == unused.status_code
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _visible(migrated_engine, name_world["attacker"], name_world["hidden_name"]) == 1
    _victim_intact(migrated_engine, name_world)


def test_lab_manager_create_other_client_name_is_saved(
    lims_app_client, name_world, migrated_engine
):
    assert _visible(migrated_engine, name_world["manager"], name_world["hidden_name"]) == 0
    response = _post_container(
        lims_app_client, _manager(name_world), name_world, name_world["hidden_name"]
    )
    _assert_created_for_caller(
        response, name_world, name_world["manager"], name_world["hidden_name"]
    )
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    _victim_intact(migrated_engine, name_world)


def test_create_same_client_hidden_name_is_refused(
    lims_app_client, name_world, migrated_engine
):
    """A name this client already stores is refused even when RLS hides the row."""
    assert _visible(migrated_engine, name_world["attacker"], name_world["colleague_name"]) == 0
    before = _named(migrated_engine, name_world["colleague_name"])
    response = _post_container(
        lims_app_client, _tech(name_world), name_world, name_world["colleague_name"]
    )
    assert response.status_code in (400, 409), response.text
    _no_foreign_notes(response, name_world)
    assert _named(migrated_engine, name_world["colleague_name"]) == before
    _colleague_intact(migrated_engine, name_world)


def test_create_visible_name_is_refused(lims_app_client, name_world, migrated_engine):
    before = _named(migrated_engine, name_world["mine_name"])
    response = _post_container(
        lims_app_client, _tech(name_world), name_world, name_world["mine_name"]
    )
    assert response.status_code in (400, 409), response.text
    assert _named(migrated_engine, name_world["mine_name"]) == before


def test_rename_to_unused_name_is_saved(lims_app_client, name_world, migrated_engine):
    fresh = f"tube-{name_world['tag']}-renamed"
    response = _patch_name(
        lims_app_client, _tech(name_world), name_world["mine_container"], fresh
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == name_world["mine_container"]
    assert body["name"] == fresh
    assert body["created_by"] == name_world["attacker"]
    assert _named(migrated_engine, fresh) == 1
    assert _named(migrated_engine, name_world["mine_name"]) == 0


def test_rename_to_other_client_name_is_saved(
    lims_app_client, name_world, migrated_engine
):
    response = _patch_name(
        lims_app_client,
        _tech(name_world),
        name_world["mine_container"],
        name_world["hidden_name"],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == name_world["mine_container"]
    assert body["name"] == name_world["hidden_name"]
    assert body["created_by"] == name_world["attacker"]
    _no_foreign_notes(response, name_world)
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, name_world["mine_name"]) == 0
    _victim_intact(migrated_engine, name_world)


def test_rename_to_same_client_hidden_name_is_refused(
    lims_app_client, name_world, migrated_engine
):
    response = _patch_name(
        lims_app_client,
        _tech(name_world),
        name_world["mine_container"],
        name_world["colleague_name"],
    )
    assert response.status_code in (400, 409), response.text
    _no_foreign_notes(response, name_world)
    assert _named(migrated_engine, name_world["colleague_name"]) == 1
    assert _named(migrated_engine, name_world["mine_name"]) == 1
    mine = _one(
        migrated_engine,
        "SELECT name FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": name_world["mine_container"]},
    )
    assert mine["name"] == name_world["mine_name"]
    _colleague_intact(migrated_engine, name_world)


def test_rename_hidden_container_by_id_is_not_found(
    lims_app_client, name_world, migrated_engine
):
    response = _patch_name(
        lims_app_client,
        _tech(name_world),
        name_world["hidden_container"],
        f"tube-{name_world['tag']}-stolen",
    )
    assert response.status_code == 404, response.text
    _no_foreign_notes(response, name_world)
    _victim_intact(migrated_engine, name_world)
    assert _named(migrated_engine, f"tube-{name_world['tag']}-stolen") == 0


def test_receive_other_client_barcode_matches_unused_barcode(
    lims_app_client, name_world, migrated_engine
):
    fresh = f"tube-{name_world['tag']}-recv-fresh"
    unused = _receive(lims_app_client, _tech(name_world), name_world, fresh)
    assert unused.status_code == 201, unused.text
    hidden = _receive(
        lims_app_client, _tech(name_world), name_world, name_world["hidden_name"]
    )
    assert hidden.status_code == 201, hidden.text
    assert hidden.status_code == unused.status_code
    barcodes = [row["barcode"] for row in hidden.json()["containers"]]
    assert name_world["hidden_name"] in barcodes
    ids = [row["id"] for row in hidden.json()["containers"]]
    assert name_world["hidden_container"] not in ids
    _no_foreign_notes(hidden, name_world)
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    _victim_intact(migrated_engine, name_world)


def test_receive_additional_other_client_barcode_is_saved(
    lims_app_client, name_world, migrated_engine
):
    primary = f"tube-{name_world['tag']}-recv-primary"
    response = _receive(
        lims_app_client,
        _tech(name_world),
        name_world,
        primary,
        additional=[name_world["hidden_name"]],
    )
    assert response.status_code == 201, response.text
    barcodes = {row["barcode"] for row in response.json()["containers"]}
    assert barcodes == {primary, name_world["hidden_name"]}
    ids = {row["id"] for row in response.json()["containers"]}
    assert name_world["hidden_container"] not in ids
    _no_foreign_notes(response, name_world)
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, primary) == 1
    _victim_intact(migrated_engine, name_world)


def test_receive_same_client_hidden_barcode_is_refused(
    lims_app_client, name_world, migrated_engine
):
    before_samples = _super(
        migrated_engine,
        "SELECT count(*) FROM samples WHERE project_id = CAST(:p AS uuid)",
        {"p": name_world["attacker_project"]},
    )
    response = _receive(
        lims_app_client, _tech(name_world), name_world, name_world["colleague_name"]
    )
    assert response.status_code in (400, 409), response.text
    _no_foreign_notes(response, name_world)
    assert _named(migrated_engine, name_world["colleague_name"]) == 1
    assert (
        _super(
            migrated_engine,
            "SELECT count(*) FROM samples WHERE project_id = CAST(:p AS uuid)",
            {"p": name_world["attacker_project"]},
        )
        == before_samples
    )
    _colleague_intact(migrated_engine, name_world)


def test_receive_visible_barcode_is_refused(lims_app_client, name_world, migrated_engine):
    response = _receive(
        lims_app_client, _tech(name_world), name_world, name_world["mine_name"]
    )
    assert response.status_code in (400, 409), response.text
    assert _named(migrated_engine, name_world["mine_name"]) == 1


def test_bulk_other_client_container_name_is_saved(
    lims_app_client, name_world, migrated_engine
):
    fresh = f"tube-{name_world['tag']}-bulk-fresh"
    unused = _bulk(lims_app_client, _tech(name_world), name_world, fresh)
    assert unused.status_code == 201, unused.text
    hidden = _bulk(
        lims_app_client, _tech(name_world), name_world, name_world["hidden_name"]
    )
    assert hidden.status_code == 201, hidden.text
    assert hidden.status_code == unused.status_code
    _no_foreign_notes(hidden, name_world)
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    _victim_intact(migrated_engine, name_world)


def test_bulk_same_client_hidden_container_name_is_refused(
    lims_app_client, name_world, migrated_engine
):
    before_samples = _super(
        migrated_engine,
        "SELECT count(*) FROM samples WHERE project_id = CAST(:p AS uuid)",
        {"p": name_world["attacker_project"]},
    )
    response = _bulk(
        lims_app_client, _tech(name_world), name_world, name_world["colleague_name"]
    )
    assert response.status_code in (400, 409), response.text
    _no_foreign_notes(response, name_world)
    assert _named(migrated_engine, name_world["colleague_name"]) == 1
    assert (
        _super(
            migrated_engine,
            "SELECT count(*) FROM samples WHERE project_id = CAST(:p AS uuid)",
            {"p": name_world["attacker_project"]},
        )
        == before_samples
    )
    _colleague_intact(migrated_engine, name_world)
