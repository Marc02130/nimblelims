"""A hidden container name must not be distinguishable from an unused name.

A lab technician who is not on the system client, and who is assigned to only
some of that client's projects, cannot read a container on another project.
``containers_select`` returns a container only when the caller can access a
sample inside it, or when it is still empty and they created it.
``has_project_access`` for this role is ``project_users`` only.

``uq_containers_name_client`` is wider than that policy: names are unique for
the whole client. ``POST /containers``, ``PATCH /containers/{id}``,
``POST /samples/receive``, and ``POST /samples/bulk-accession`` look the name
up only among rows the policy returns, then save it under the index. The
insert stamps ``client_id`` from the caller. A hidden collision and an unused
name must produce the same response, and the unused name is one the caller is
allowed to save, so the hidden name has to be saved too. The other project's
container stays in place and stays unreadable. A name the caller can already
read is still rejected.

These tests call the HTTP routes as ``lims_app`` with row-level security. A
fix that only repeats the visible-row lookup still misses the hidden row and
still hits the index, so the two outcomes still differ.

Not covered here:
- Aliquot plan execute (``AliquotPlanService._execute_transfer`` inserts
  ``dest_container_name`` and re-raises ``IntegrityError``).
- Batch QC vessels. The container name is ``QC-{batch.name}-{n}``; the caller
  submits the batch name.
- ``POST /containers`` with the name omitted. The server mints that name.
- Experiment barcode scan. It only reads containers the policy returns.
"""
from __future__ import annotations

import json
import re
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
TECH_ROLE = "Lab Technician"
MANAGER_ROLE = "Lab Manager"

# Obvious placeholder. Requests use a bearer token, not this value.
_PASSWORD_PLACEHOLDER = "placeholder"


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
        # A saved row's body carries new ids. Only an error detail can
        # distinguish a hidden name from an unused one.
        if status_code < 300:
            detail = None
        elif isinstance(payload, dict):
            detail = payload.get("detail")
        else:
            detail = payload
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
    return (status_code, detail)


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
            "client_id": world["client"],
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


def _no_hidden_notes(response, world) -> None:
    body = response.text
    assert world["hidden_description"] not in body
    assert world["hidden_container"] not in body
    assert world["hidden_sample"] not in body


def _hidden_intact(engine, world) -> None:
    row = _one(
        engine,
        """
        SELECT id::text AS id, name, description, created_by::text AS created_by,
               client_id::text AS client_id
        FROM containers WHERE id = CAST(:id AS uuid)
        """,
        {"id": world["hidden_container"]},
    )
    assert row is not None
    assert row["id"] == world["hidden_container"]
    assert row["name"] == world["hidden_name"]
    assert row["description"] == world["hidden_description"]
    assert row["created_by"] == world["colleague"]
    assert row["client_id"] == world["client"]


def _assert_same_outcome(hidden_response, unused_response, hidden_name, unused_name, world):
    _no_hidden_notes(hidden_response, world)
    _no_hidden_notes(unused_response, world)
    assert _signature(hidden_response, hidden_name) == _signature(
        unused_response, unused_name
    ), (
        hidden_response.status_code,
        hidden_response.text,
        unused_response.status_code,
        unused_response.text,
    )
    # An unused name is one the caller is allowed to save. The hidden name
    # has to follow that same outcome, including a row that was written.
    assert unused_response.status_code < 300, unused_response.text


def _sample_count(engine, project_id: str) -> int:
    return int(
        _super(
            engine,
            "SELECT count(*) FROM samples WHERE project_id = CAST(:p AS uuid)",
            {"p": project_id},
        )
        or 0
    )


@pytest.fixture
def name_world(migrated_engine):
    """One client, a project-scoped lab tech, and a tube on the other project."""
    tag = uuid4().hex[:10]
    ids = {
        "client": str(uuid4()),
        "attacker": str(uuid4()),
        "manager": str(uuid4()),
        "colleague": str(uuid4()),
        "attacker_project": str(uuid4()),
        "colleague_project": str(uuid4()),
        "tube": str(uuid4()),
        "hidden_sample": str(uuid4()),
        "hidden_container": str(uuid4()),
        "mine_sample": str(uuid4()),
        "mine_container": str(uuid4()),
        "spare_sample": str(uuid4()),
        "spare_container": str(uuid4()),
        "hidden_name": f"tube-{tag}-hidden",
        "mine_name": f"tube-{tag}-mine",
        "spare_name": f"tube-{tag}-spare",
        "hidden_description": f"hidden-notes-{tag}",
        "attacker_username": f"scn_tech_{tag}",
        "manager_username": f"scn_mgr_{tag}",
        "colleague_username": f"scn_peer_{tag}",
        "tag": tag,
    }
    password_hash = get_password_hash(_PASSWORD_PLACEHOLDER)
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
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, description, active, billing_info, abbreviation)
                VALUES (CAST(:id AS uuid), :name, '', true, '{}'::jsonb, :abbr)
                """
            ),
            {
                "id": ids["client"],
                "name": f"Scn Client {tag}",
                "abbr": f"SC{tag[:6]}",
            },
        )
        for key, username, role_key in (
            ("attacker", ids["attacker_username"], "tech_role"),
            ("manager", ids["manager_username"], "manager_role"),
            ("colleague", ids["colleague_username"], "tech_role"),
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
                    "client": ids["client"],
                },
            )
        for key, name in (
            ("attacker_project", f"Scn Attacker Project {tag}"),
            ("colleague_project", f"Scn Colleague Project {tag}"),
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
                    "client": ids["client"],
                    "status": project_status,
                },
            )
        for project_key, user_key in (
            ("attacker_project", "attacker"),
            ("attacker_project", "manager"),
            ("colleague_project", "colleague"),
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
            {"id": ids["tube"], "name": f"Scn Tube {tag}"},
        )
        vessels = (
            (
                "hidden_sample",
                "hidden_container",
                "colleague_project",
                "colleague",
                ids["hidden_name"],
                ids["hidden_description"],
            ),
            (
                "mine_sample",
                "mine_container",
                "attacker_project",
                "attacker",
                ids["mine_name"],
                "",
            ),
            (
                "spare_sample",
                "spare_container",
                "attacker_project",
                "attacker",
                ids["spare_name"],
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
                    "name": f"Scn Sample {sample_key} {tag}",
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
            "prefix": f"%{tag}%",
            "tube": ids["tube"],
            "u1": ids["attacker"],
            "u2": ids["manager"],
            "u3": ids["colleague"],
            "c1": ids["client"],
        }
        projects = "CAST(:p1 AS uuid), CAST(:p2 AS uuid)"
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
                WHERE id IN (CAST(:u1 AS uuid), CAST(:u2 AS uuid), CAST(:u3 AS uuid))
                """
            ),
            scope,
        )
        conn.execute(text("DELETE FROM clients WHERE id = CAST(:c1 AS uuid)"), scope)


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
    """The technician cannot already read the other project's tube."""
    assert _visible(migrated_engine, name_world["attacker"], name_world["hidden_name"]) == 0
    assert _named(migrated_engine, name_world["hidden_name"]) == 1
    hidden_client = _one(
        migrated_engine,
        "SELECT client_id::text AS client_id FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": name_world["hidden_container"]},
    )
    assert hidden_client["client_id"] == name_world["client"]
    response = lims_app_client.get(
        f"/containers/{name_world['hidden_container']}",
        headers=_tech(name_world),
    )
    assert response.status_code == 404, response.text
    _no_hidden_notes(response, name_world)
    assert name_world["hidden_name"] not in response.text
    own = lims_app_client.get(
        f"/containers/{name_world['mine_container']}",
        headers=_tech(name_world),
    )
    assert own.status_code == 200, own.text
    assert own.json()["name"] == name_world["mine_name"]


def test_create_hidden_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    """Creating a container with a hidden name must look like an unused name."""
    assert _visible(migrated_engine, name_world["attacker"], name_world["hidden_name"]) == 0
    fresh = f"tube-{name_world['tag']}-fresh-create"
    hidden = _post_container(
        lims_app_client, _tech(name_world), name_world, name_world["hidden_name"]
    )
    unused = _post_container(lims_app_client, _tech(name_world), name_world, fresh)
    _assert_same_outcome(
        hidden, unused, name_world["hidden_name"], fresh, name_world
    )
    body = hidden.json()
    assert body["name"] == name_world["hidden_name"]
    assert body["id"] != name_world["hidden_container"]
    assert body["created_by"] == name_world["attacker"]
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, fresh) == 1
    assert _visible(migrated_engine, name_world["attacker"], name_world["hidden_name"]) == 1
    _hidden_intact(migrated_engine, name_world)
    still_hidden = lims_app_client.get(
        f"/containers/{name_world['hidden_container']}",
        headers=_tech(name_world),
    )
    assert still_hidden.status_code == 404, still_hidden.text


def test_lab_manager_create_hidden_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    """A lab manager limited to one project is under the same project policy."""
    assert _visible(migrated_engine, name_world["manager"], name_world["hidden_name"]) == 0
    fresh = f"tube-{name_world['tag']}-mgr-fresh"
    hidden = _post_container(
        lims_app_client, _manager(name_world), name_world, name_world["hidden_name"]
    )
    unused = _post_container(lims_app_client, _manager(name_world), name_world, fresh)
    _assert_same_outcome(
        hidden, unused, name_world["hidden_name"], fresh, name_world
    )
    assert hidden.json()["created_by"] == name_world["manager"]
    assert hidden.json()["id"] != name_world["hidden_container"]
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    _hidden_intact(migrated_engine, name_world)


def test_rename_hidden_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    """Renaming onto a hidden name must look like renaming onto an unused name."""
    fresh = f"tube-{name_world['tag']}-renamed"
    hidden = _patch_name(
        lims_app_client,
        _tech(name_world),
        name_world["mine_container"],
        name_world["hidden_name"],
    )
    unused = _patch_name(
        lims_app_client,
        _tech(name_world),
        name_world["spare_container"],
        fresh,
    )
    _assert_same_outcome(
        hidden, unused, name_world["hidden_name"], fresh, name_world
    )
    assert hidden.json()["id"] == name_world["mine_container"]
    assert hidden.json()["name"] == name_world["hidden_name"]
    assert hidden.json()["created_by"] == name_world["attacker"]
    assert unused.json()["id"] == name_world["spare_container"]
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, fresh) == 1
    assert _named(migrated_engine, name_world["mine_name"]) == 0
    _hidden_intact(migrated_engine, name_world)
    still_hidden = lims_app_client.get(
        f"/containers/{name_world['hidden_container']}",
        headers=_tech(name_world),
    )
    assert still_hidden.status_code == 404, still_hidden.text


def test_receive_hidden_barcode_matches_unused_barcode(
    lims_app_client, name_world, migrated_engine
):
    """Receiving a sample on a hidden barcode must look like an unused barcode."""
    fresh = f"tube-{name_world['tag']}-recv-fresh"
    before = _sample_count(migrated_engine, name_world["attacker_project"])
    hidden = _receive(
        lims_app_client, _tech(name_world), name_world, name_world["hidden_name"]
    )
    unused = _receive(lims_app_client, _tech(name_world), name_world, fresh)
    _assert_same_outcome(
        hidden, unused, name_world["hidden_name"], fresh, name_world
    )
    barcodes = [row["barcode"] for row in hidden.json()["containers"]]
    ids = [row["id"] for row in hidden.json()["containers"]]
    assert name_world["hidden_name"] in barcodes
    assert name_world["hidden_container"] not in ids
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, fresh) == 1
    assert _sample_count(migrated_engine, name_world["attacker_project"]) == before + 2
    _hidden_intact(migrated_engine, name_world)


def test_receive_additional_hidden_barcode_matches_unused(
    lims_app_client, name_world, migrated_engine
):
    """An extra barcode on receive is the same name check as the primary one."""
    primary_hidden = f"tube-{name_world['tag']}-recv-primary-h"
    primary_fresh = f"tube-{name_world['tag']}-recv-primary-u"
    extra_fresh = f"tube-{name_world['tag']}-recv-extra"
    hidden = _receive(
        lims_app_client,
        _tech(name_world),
        name_world,
        primary_hidden,
        additional=[name_world["hidden_name"]],
    )
    unused = _receive(
        lims_app_client,
        _tech(name_world),
        name_world,
        primary_fresh,
        additional=[extra_fresh],
    )
    _assert_same_outcome(
        hidden,
        unused,
        name_world["hidden_name"],
        extra_fresh,
        name_world,
    )
    barcodes = {row["barcode"] for row in hidden.json()["containers"]}
    ids = {row["id"] for row in hidden.json()["containers"]}
    assert barcodes == {primary_hidden, name_world["hidden_name"]}
    assert name_world["hidden_container"] not in ids
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, extra_fresh) == 1
    _hidden_intact(migrated_engine, name_world)


def test_bulk_hidden_container_name_matches_unused(
    lims_app_client, name_world, migrated_engine
):
    """Bulk accession submits the container name through the same index."""
    fresh = f"tube-{name_world['tag']}-bulk-fresh"
    before = _sample_count(migrated_engine, name_world["attacker_project"])
    hidden = _bulk(
        lims_app_client, _tech(name_world), name_world, name_world["hidden_name"]
    )
    unused = _bulk(lims_app_client, _tech(name_world), name_world, fresh)
    _assert_same_outcome(
        hidden, unused, name_world["hidden_name"], fresh, name_world
    )
    assert _named(migrated_engine, name_world["hidden_name"]) == 2
    assert _named(migrated_engine, fresh) == 1
    assert _sample_count(migrated_engine, name_world["attacker_project"]) == before + 2
    _hidden_intact(migrated_engine, name_world)
    still_hidden = lims_app_client.get(
        f"/containers/{name_world['hidden_container']}",
        headers=_tech(name_world),
    )
    assert still_hidden.status_code == 404, still_hidden.text


def test_create_visible_name_still_conflicts(lims_app_client, name_world, migrated_engine):
    """A name the technician can already read is still rejected."""
    before = _named(migrated_engine, name_world["mine_name"])
    response = _post_container(
        lims_app_client, _tech(name_world), name_world, name_world["mine_name"]
    )
    assert response.status_code >= 400, response.text
    _no_hidden_notes(response, name_world)
    assert _named(migrated_engine, name_world["mine_name"]) == before
    own = lims_app_client.get(
        f"/containers/{name_world['mine_container']}",
        headers=_tech(name_world),
    )
    assert own.status_code == 200, own.text
    assert own.json()["name"] == name_world["mine_name"]


def test_rename_visible_name_still_conflicts(lims_app_client, name_world, migrated_engine):
    response = _patch_name(
        lims_app_client,
        _tech(name_world),
        name_world["mine_container"],
        name_world["spare_name"],
    )
    assert response.status_code >= 400, response.text
    _no_hidden_notes(response, name_world)
    mine = _one(
        migrated_engine,
        "SELECT name FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": name_world["mine_container"]},
    )
    spare = _one(
        migrated_engine,
        "SELECT name FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": name_world["spare_container"]},
    )
    assert mine["name"] == name_world["mine_name"]
    assert spare["name"] == name_world["spare_name"]


def test_receive_visible_barcode_still_conflicts(
    lims_app_client, name_world, migrated_engine
):
    before_samples = _sample_count(migrated_engine, name_world["attacker_project"])
    before = _named(migrated_engine, name_world["mine_name"])
    response = _receive(
        lims_app_client, _tech(name_world), name_world, name_world["mine_name"]
    )
    assert response.status_code >= 400, response.text
    _no_hidden_notes(response, name_world)
    assert _named(migrated_engine, name_world["mine_name"]) == before
    assert _sample_count(migrated_engine, name_world["attacker_project"]) == before_samples
