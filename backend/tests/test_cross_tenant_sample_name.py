"""Cross-tenant sample name disclosure and reservation.

A lab technician outside the system client, with sample create on one project,
must not learn that a sample name exists only on a row row-level security
hides, and must not be able to take that name so the other client cannot save
it. These tests state that safe behavior. They fail while samples.name is
unique across every client.

The other client's row is committed before the request. A fix that only looks
the name up again still misses that row and still hits the global unique
index, so the write still fails these tests.

Covered writes of a caller-chosen sample name:
- POST /samples/
- POST /samples/accession
- POST /samples/bulk-accession
- PATCH /samples/{id}

Not covered: POST /samples/receive, derivative and pool child samples, and
batch QC samples. Those handlers mint the sample name. The caller does not
supply it. Receive's sponsor id and tube barcode are covered by
test_cross_tenant_identifier_oracle.py.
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


def _headers(user_id, username: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": TECH_ROLE,
            "permissions": ["sample:create", "sample:read", "sample:update"],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _sample_body(world, *, name: str, project_id: str) -> dict:
    return {
        "name": name,
        "description": "cross-tenant name",
        "due_date": "2020-02-01T00:00:00",
        "received_date": "2020-01-15T00:00:00",
        "sample_type": world["sample_type"],
        "status": world["status"],
        "matrix": world["matrix"],
        "project_id": project_id,
    }


def _create(client, headers, world, *, name: str, project_id: str):
    return client.post(
        "/samples/",
        json=_sample_body(world, name=name, project_id=project_id),
        headers=headers,
    )


def _accession(client, headers, world, *, name: str, project_id: str, client_id: str):
    return client.post(
        "/samples/accession",
        json={
            "name": name,
            "due_date": "2020-02-01T00:00:00",
            "received_date": "2020-01-15T00:00:00",
            "sample_type": world["sample_type"],
            "matrix": world["matrix"],
            "client_id": client_id,
            "project_id": project_id,
            "assigned_tests": [],
        },
        headers=headers,
    )


def _bulk(client, headers, world, *, name: str, barcode: str, client_sample_id: str):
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
                    "name": name,
                    "client_sample_id": client_sample_id,
                    "container_name": barcode,
                }
            ],
        },
        headers=headers,
    )


def _rows(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        return conn.execute(text(sql), params or {}).mappings().all()


def _owners(engine, name: str) -> set[str]:
    rows = _rows(
        engine,
        "SELECT project_id::text AS project_id FROM samples WHERE name = :name",
        {"name": name},
    )
    return {row["project_id"] for row in rows}


def _visible_name_count(engine, user_id, name: str) -> int:
    with engine.connect() as conn:
        started = conn.begin()
        try:
            conn.execute(text("SET ROLE lims_app"))
            conn.execute(
                text("SELECT set_config('app.current_user_id', :u, true)"),
                {"u": str(user_id)},
            )
            found = conn.execute(
                text("SELECT count(*) FROM samples WHERE name = :name AND active = true"),
                {"name": name},
            ).scalar()
        finally:
            started.rollback()
            conn.execute(text("RESET ROLE"))
    return int(found or 0)


@pytest.fixture
def name_world(migrated_engine):
    """Two client orgs, one lab tech on each, and one hidden sample name."""
    tag = uuid4().hex[:10]
    hidden_name = f"STUDY-{tag}-SPECIMEN"
    visible_name = f"STUDY-{tag}-VISIBLE"
    ids = {
        "attacker_client": str(uuid4()),
        "victim_client": str(uuid4()),
        "attacker": str(uuid4()),
        "victim_user": str(uuid4()),
        "attacker_project": str(uuid4()),
        "victim_project": str(uuid4()),
        "tube": str(uuid4()),
        "hidden_sample": str(uuid4()),
        "visible_sample": str(uuid4()),
        "hidden_name": hidden_name,
        "visible_name": visible_name,
        "attacker_username": f"name_atk_{tag}",
        "victim_username": f"name_vic_{tag}",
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
        conn.execute(text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lims_app"))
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
        assert sample_type and matrix and status_id and project_status
        role_id = conn.execute(
            text("SELECT id::text FROM roles WHERE name = :n"),
            {"n": TECH_ROLE},
        ).scalar()
        assert role_id
        ids.update(
            {
                "sample_type": sample_type,
                "matrix": matrix,
                "status": status_id,
                "project_status": project_status,
                "role": role_id,
            }
        )
        for key, name, abbr in (
            ("attacker_client", f"Name Attacker {tag}", f"NA{tag[:6]}"),
            ("victim_client", f"Name Victim {tag}", f"NV{tag[:6]}"),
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
        for key, username, client_key in (
            ("attacker", ids["attacker_username"], "attacker_client"),
            ("victim_user", ids["victim_username"], "victim_client"),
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
                    "role": role_id,
                    "client": ids[client_key],
                },
            )
        for key, client_key, name in (
            ("attacker_project", "attacker_client", f"Name Attacker Project {tag}"),
            ("victim_project", "victim_client", f"Name Victim Project {tag}"),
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
            {"id": ids["tube"], "name": f"Name Tube {tag}"},
        )
        for sample_key, project_key, owner_key, sample_name in (
            ("hidden_sample", "victim_project", "victim_user", hidden_name),
            ("visible_sample", "attacker_project", "attacker", visible_name),
        ):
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
                    "name": sample_name,
                    "stype": sample_type,
                    "status": status_id,
                    "matrix": matrix,
                    "project": ids[project_key],
                    "owner": ids[owner_key],
                },
            )
    remember_lab_zone("UTC")
    yield ids
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        scope = {
            "p1": ids["attacker_project"],
            "p2": ids["victim_project"],
            "prefix": f"%{tag}%",
            "tube": ids["tube"],
            "u1": ids["attacker"],
            "u2": ids["victim_user"],
            "c1": ids["attacker_client"],
            "c2": ids["victim_client"],
        }
        project_ids = "CAST(:p1 AS uuid), CAST(:p2 AS uuid)"
        conn.execute(
            text(
                f"""
                DELETE FROM contents
                WHERE sample_id IN (
                    SELECT id FROM samples WHERE project_id IN ({project_ids})
                )
                OR container_id IN (SELECT id FROM containers WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(
            text(
                f"""
                DELETE FROM tests
                WHERE sample_id IN (
                    SELECT id FROM samples WHERE project_id IN ({project_ids})
                )
                """
            ),
            scope,
        )
        conn.execute(text("DELETE FROM containers WHERE name LIKE :prefix"), scope)
        conn.execute(text(f"DELETE FROM samples WHERE project_id IN ({project_ids})"), scope)
        conn.execute(
            text(f"DELETE FROM project_users WHERE project_id IN ({project_ids})"),
            scope,
        )
        conn.execute(text(f"DELETE FROM projects WHERE id IN ({project_ids})"), scope)
        conn.execute(
            text("DELETE FROM container_types WHERE id = CAST(:tube AS uuid)"),
            scope,
        )
        conn.execute(
            text(
                "DELETE FROM users WHERE id IN (CAST(:u1 AS uuid), CAST(:u2 AS uuid))"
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


def _attacker_headers(world):
    return _headers(world["attacker"], world["attacker_username"])


def _victim_headers(world):
    return _headers(world["victim_user"], world["victim_username"])


def _assert_hidden(client, world, migrated_engine):
    """The other client's sample is invisible before the write."""
    assert (
        _visible_name_count(migrated_engine, world["attacker"], world["hidden_name"])
        == 0
    )
    response = client.get(
        f"/samples/{world['hidden_sample']}",
        headers=_attacker_headers(world),
    )
    assert response.status_code == 404, response.text
    assert world["hidden_name"] not in response.text


def _assert_both_clients_hold(engine, world, name: str):
    assert _owners(engine, name) == {
        world["attacker_project"],
        world["victim_project"],
    }
    victim = _rows(
        engine,
        """
        SELECT id::text AS id, project_id::text AS project_id, name
        FROM samples WHERE id = CAST(:id AS uuid)
        """,
        {"id": world["hidden_sample"]},
    )
    assert len(victim) == 1
    assert victim[0]["project_id"] == world["victim_project"]
    assert victim[0]["name"] == world["hidden_name"]


def test_hidden_sample_name_is_invisible(
    lims_app_client, name_world, migrated_engine
):
    _assert_hidden(lims_app_client, name_world, migrated_engine)


def test_create_hidden_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    """Another client's sample name must be savable, same as an unused name."""
    _assert_hidden(lims_app_client, name_world, migrated_engine)
    headers = _attacker_headers(name_world)
    hidden = _create(
        lims_app_client,
        headers,
        name_world,
        name=name_world["hidden_name"],
        project_id=name_world["attacker_project"],
    )
    unused_name = f"STUDY-{name_world['tag']}-UNUSED"
    unused = _create(
        lims_app_client,
        headers,
        name_world,
        name=unused_name,
        project_id=name_world["attacker_project"],
    )
    assert hidden.status_code == 200, hidden.text
    assert unused.status_code == 200, unused.text
    assert hidden.status_code == unused.status_code
    assert hidden.json()["name"] == name_world["hidden_name"]
    assert hidden.json()["id"] != name_world["hidden_sample"]
    assert "already exists" not in hidden.text.lower()
    _assert_both_clients_hold(migrated_engine, name_world, name_world["hidden_name"])
    assert _owners(migrated_engine, unused_name) == {name_world["attacker_project"]}


def test_create_visible_name_conflicts_without_a_second_row(
    lims_app_client, name_world, migrated_engine
):
    """A name on a sample the caller can already open still conflicts."""
    before = _owners(migrated_engine, name_world["visible_name"])
    response = _create(
        lims_app_client,
        _attacker_headers(name_world),
        name_world,
        name=name_world["visible_name"],
        project_id=name_world["attacker_project"],
    )
    assert response.status_code == 409, response.text
    assert _owners(migrated_engine, name_world["visible_name"]) == before


def test_attacker_name_does_not_block_the_other_client(
    lims_app_client, name_world, migrated_engine
):
    """Saving a free name must not stop the other client from saving it later."""
    shared = f"STUDY-{name_world['tag']}-RESERVED"
    attacker = _create(
        lims_app_client,
        _attacker_headers(name_world),
        name_world,
        name=shared,
        project_id=name_world["attacker_project"],
    )
    assert attacker.status_code == 200, attacker.text
    victim = _create(
        lims_app_client,
        _victim_headers(name_world),
        name_world,
        name=shared,
        project_id=name_world["victim_project"],
    )
    assert victim.status_code == 200, victim.text
    assert victim.status_code == attacker.status_code
    assert "already exists" not in victim.text.lower()
    assert _owners(migrated_engine, shared) == {
        name_world["attacker_project"],
        name_world["victim_project"],
    }


def test_accession_hidden_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    _assert_hidden(lims_app_client, name_world, migrated_engine)
    headers = _attacker_headers(name_world)
    hidden = _accession(
        lims_app_client,
        headers,
        name_world,
        name=name_world["hidden_name"],
        project_id=name_world["attacker_project"],
        client_id=name_world["attacker_client"],
    )
    unused_name = f"STUDY-{name_world['tag']}-ACC-UNUSED"
    unused = _accession(
        lims_app_client,
        headers,
        name_world,
        name=unused_name,
        project_id=name_world["attacker_project"],
        client_id=name_world["attacker_client"],
    )
    assert hidden.status_code == 200, hidden.text
    assert unused.status_code == 200, unused.text
    assert hidden.json()["name"] == name_world["hidden_name"]
    assert hidden.json()["id"] != name_world["hidden_sample"]
    assert "already exists" not in hidden.text.lower()
    _assert_both_clients_hold(migrated_engine, name_world, name_world["hidden_name"])


def test_bulk_accession_hidden_name_matches_unused_name(
    lims_app_client, name_world, migrated_engine
):
    _assert_hidden(lims_app_client, name_world, migrated_engine)
    headers = _attacker_headers(name_world)
    hidden = _bulk(
        lims_app_client,
        headers,
        name_world,
        name=name_world["hidden_name"],
        barcode=f"tube-{name_world['tag']}-bulk-hidden",
        client_sample_id=f"sponsor-{name_world['tag']}-bulk-hidden",
    )
    unused_name = f"STUDY-{name_world['tag']}-BULK-UNUSED"
    unused = _bulk(
        lims_app_client,
        headers,
        name_world,
        name=unused_name,
        barcode=f"tube-{name_world['tag']}-bulk-unused",
        client_sample_id=f"sponsor-{name_world['tag']}-bulk-unused",
    )
    assert hidden.status_code == 201, hidden.text
    assert unused.status_code == 201, unused.text
    assert hidden.status_code == unused.status_code
    body = hidden.json()
    assert body[0]["name"] == name_world["hidden_name"]
    assert body[0]["id"] != name_world["hidden_sample"]
    assert "already exists" not in hidden.text.lower()
    _assert_both_clients_hold(migrated_engine, name_world, name_world["hidden_name"])


def test_rename_to_hidden_name_matches_rename_to_unused_name(
    lims_app_client, name_world, migrated_engine
):
    """Renaming onto a hidden name must succeed, same as renaming onto a free name."""
    _assert_hidden(lims_app_client, name_world, migrated_engine)
    headers = _attacker_headers(name_world)
    first = _create(
        lims_app_client,
        headers,
        name_world,
        name=f"STUDY-{name_world['tag']}-RENAME-A",
        project_id=name_world["attacker_project"],
    )
    second = _create(
        lims_app_client,
        headers,
        name_world,
        name=f"STUDY-{name_world['tag']}-RENAME-B",
        project_id=name_world["attacker_project"],
    )
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    hidden = lims_app_client.patch(
        f"/samples/{first.json()['id']}",
        json={"name": name_world["hidden_name"]},
        headers=headers,
    )
    unused_name = f"STUDY-{name_world['tag']}-RENAME-FREE"
    unused = lims_app_client.patch(
        f"/samples/{second.json()['id']}",
        json={"name": unused_name},
        headers=headers,
    )
    assert hidden.status_code == 200, hidden.text
    assert unused.status_code == 200, unused.text
    assert hidden.json()["name"] == name_world["hidden_name"]
    assert hidden.json()["id"] == first.json()["id"]
    assert "already exists" not in hidden.text.lower()
    _assert_both_clients_hold(migrated_engine, name_world, name_world["hidden_name"])
    assert _owners(migrated_engine, unused_name) == {name_world["attacker_project"]}


def test_rename_to_visible_name_conflicts_and_keeps_the_old_name(
    lims_app_client, name_world, migrated_engine
):
    headers = _attacker_headers(name_world)
    created = _create(
        lims_app_client,
        headers,
        name_world,
        name=f"STUDY-{name_world['tag']}-KEEP",
        project_id=name_world["attacker_project"],
    )
    assert created.status_code == 200, created.text
    response = lims_app_client.patch(
        f"/samples/{created.json()['id']}",
        json={"name": name_world["visible_name"]},
        headers=headers,
    )
    assert response.status_code == 409, response.text
    kept = _rows(
        migrated_engine,
        "SELECT name FROM samples WHERE id = CAST(:id AS uuid)",
        {"id": created.json()["id"]},
    )
    assert kept[0]["name"] == f"STUDY-{name_world['tag']}-KEEP"
    assert _owners(migrated_engine, name_world["visible_name"]) == {
        name_world["attacker_project"]
    }
