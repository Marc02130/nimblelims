"""Cross-tenant identifier oracle on sample receiving.

A lab technician outside the system client, with sample create on one project,
must not learn that a sponsor sample id or tube barcode exists only on a row
that row-level security hides. These tests state that safe behavior. They fail
while the global unique indexes still reject the hidden row, or while the
conflict text names the constraint.

The hidden sponsor id is committed before the request. A fix that only repeats
the same visibility query still misses that row and still hits the global
unique index, so the receive still fails these tests.

Not covered:
- Aliquot execute destination names. The handler re-raises IntegrityError, and
  the app-wide handler already answers with one generic unique-violation
  response. It does not have receive's two different conflict texts.
- Batch QC container names. Those names are built from the batch name, and the
  create-batch handler copies the database error into the response. That flow
  is separate from receive.
- POST /samples and PATCH /samples. SampleCreate includes client_sample_id,
  but create_sample does not write the column. SampleUpdate does not accept it.
- POST /samples/accession does not write client_sample_id.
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

# Words that tell the caller which hidden unique index fired.
_LEAK_WORDS = (
    "barcode",
    "unique",
    "constraint",
    "client_sample",
    "idx_",
    "violat",
    "duplicate key",
)


def _headers(user_id, username: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": TECH_ROLE,
            "permissions": ["sample:create", "sample:read"],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _receive(client, headers, world, *, barcode, client_sample_id, project_id=None, additional=None):
    payload = {
        "container_barcode": barcode,
        "sample_type": world["sample_type"],
        "project_id": str(project_id or world["attacker_project"]),
        "container_type_id": world["tube"],
    }
    if additional:
        payload["additional_container_barcodes"] = list(additional)
    if client_sample_id is not None:
        payload["client_sample_id"] = client_sample_id
    return client.post("/samples/receive", json=payload, headers=headers)


def _bulk(client, headers, world, *, name, barcode, client_sample_id):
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


def _super(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        return conn.execute(text(sql), params or {}).scalar()


def _rows(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        return conn.execute(text(sql), params or {}).mappings().all()


def _visible_sample_count(engine, user_id, client_sample_id) -> int:
    with engine.connect() as conn:
        started = conn.begin()
        try:
            conn.execute(text("SET ROLE lims_app"))
            conn.execute(
                text("SELECT set_config('app.current_user_id', :u, true)"),
                {"u": str(user_id)},
            )
            found = conn.execute(
                text(
                    "SELECT count(*) FROM samples "
                    "WHERE client_sample_id = :csid AND active = true"
                ),
                {"csid": client_sample_id},
            ).scalar()
        finally:
            started.rollback()
            conn.execute(text("RESET ROLE"))
    return int(found or 0)


def _caller_samples(engine, project_id) -> int:
    return int(
        _super(
            engine,
            "SELECT count(*) FROM samples WHERE project_id = CAST(:p AS uuid)",
            {"p": str(project_id)},
        )
        or 0
    )


def _containers_named(engine, name) -> int:
    return int(
        _super(
            engine,
            "SELECT count(*) FROM containers WHERE name = :n",
            {"n": name},
        )
        or 0
    )


def _conflict_text_hides_identifier(response, *needles: str) -> str:
    """Return 'created' or 'conflict'. A conflict must not name the identifier or the index."""
    if response.status_code == 201:
        return "created"
    assert response.status_code in (400, 409), response.text
    body = response.text
    for needle in needles:
        assert needle not in body, body
    lowered = body.lower()
    for word in _LEAK_WORDS:
        assert word not in lowered, body
    return "conflict"


@pytest.fixture
def oracle_world(migrated_engine):
    """Two clients, a non-system lab tech, and one hidden sample with a tube."""
    tag = uuid4().hex[:10]
    ids = {
        "attacker_client": str(uuid4()),
        "victim_client": str(uuid4()),
        "attacker": str(uuid4()),
        "victim_user": str(uuid4()),
        "system_tech": str(uuid4()),
        "attacker_project": str(uuid4()),
        "victim_project": str(uuid4()),
        "system_project": str(uuid4()),
        "tube": str(uuid4()),
        "hidden_sample": str(uuid4()),
        "hidden_container": str(uuid4()),
        "visible_sample": str(uuid4()),
        "visible_container": str(uuid4()),
        "hidden_sponsor": f"sponsor-{tag}",
        "hidden_barcode": f"tube-{tag}-hidden",
        "visible_sponsor": f"sponsor-{tag}-visible",
        "visible_barcode": f"tube-{tag}-visible",
        "attacker_username": f"orc_tech_{tag}",
        "system_username": f"orc_sys_{tag}",
        "tag": tag,
    }
    password_hash = get_password_hash("placeholder")
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        # start.sh grants these after Alembic. The migrated fixture stops at upgrade.
        conn.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE "
                "ON ALL TABLES IN SCHEMA public TO lims_app"
            )
        )
        conn.execute(
            text(
                "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lims_app"
            )
        )
        conn.execute(text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "UPDATE lab_settings SET timezone = 'UTC' "
                "WHERE id = CAST(:id AS uuid)"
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
            ("attacker_client", f"Orc Attacker {tag}", f"OA{tag[:6]}"),
            ("victim_client", f"Orc Victim {tag}", f"OV{tag[:6]}"),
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
            ("victim_user", f"orc_victim_{tag}", "victim_client"),
            ("system_tech", ids["system_username"], None),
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
                    "client": SYSTEM_CLIENT_ID if client_key is None else ids[client_key],
                },
            )
        for key, client_key, name in (
            ("attacker_project", "attacker_client", f"Orc Attacker Project {tag}"),
            ("victim_project", "victim_client", f"Orc Victim Project {tag}"),
            ("system_project", None, f"Orc System Project {tag}"),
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
                    "client": SYSTEM_CLIENT_ID if client_key is None else ids[client_key],
                    "status": project_status,
                },
            )
        for project_key, user_key in (
            ("attacker_project", "attacker"),
            ("system_project", "system_tech"),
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
            {"id": ids["tube"], "name": f"Orc Tube {tag}"},
        )
        for sample_key, container_key, project_key, owner_key, sponsor, barcode in (
            (
                "hidden_sample",
                "hidden_container",
                "victim_project",
                "victim_user",
                ids["hidden_sponsor"],
                ids["hidden_barcode"],
            ),
            (
                "visible_sample",
                "visible_container",
                "attacker_project",
                "attacker",
                ids["visible_sponsor"],
                ids["visible_barcode"],
            ),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO samples (
                        id, name, description, active, sample_type, status, matrix,
                        project_id, client_sample_id, created_by, modified_by,
                        custom_attributes
                    )
                    VALUES (
                        CAST(:id AS uuid), :name, '', true,
                        CAST(:stype AS uuid), CAST(:status AS uuid), CAST(:matrix AS uuid),
                        CAST(:project AS uuid), :csid, CAST(:owner AS uuid), CAST(:owner AS uuid),
                        '{}'::jsonb
                    )
                    """
                ),
                {
                    "id": ids[sample_key],
                    "name": f"Orc Sample {sample_key} {tag}",
                    "stype": sample_type,
                    "status": status_id,
                    "matrix": matrix,
                    "project": ids[project_key],
                    "csid": sponsor,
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
                        CAST(:id AS uuid), :name, '', true, 1, 1, CAST(:tube AS uuid),
                        CAST(:owner AS uuid), CAST(:owner AS uuid)
                    )
                    """
                ),
                {
                    "id": ids[container_key],
                    "name": barcode,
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
            "p2": ids["victim_project"],
            "p3": ids["system_project"],
            "prefix": f"%{tag}%",
            "tube": ids["tube"],
            "u1": ids["attacker"],
            "u2": ids["victim_user"],
            "u3": ids["system_tech"],
            "c1": ids["attacker_client"],
            "c2": ids["victim_client"],
        }
        project_ids = "CAST(:p1 AS uuid), CAST(:p2 AS uuid), CAST(:p3 AS uuid)"
        conn.execute(
            text(
                f"""
                DELETE FROM contents
                WHERE sample_id IN (
                    SELECT id FROM samples WHERE project_id IN ({project_ids})
                )
                OR container_id IN (
                    SELECT id FROM containers WHERE name LIKE :prefix
                )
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
        conn.execute(
            text("DELETE FROM containers WHERE name LIKE :prefix"),
            scope,
        )
        conn.execute(
            text(f"DELETE FROM samples WHERE project_id IN ({project_ids})"),
            scope,
        )
        conn.execute(
            text(f"DELETE FROM project_users WHERE project_id IN ({project_ids})"),
            scope,
        )
        conn.execute(
            text(f"DELETE FROM projects WHERE id IN ({project_ids})"),
            scope,
        )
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
        conn.execute(
            text(
                """
                DELETE FROM clients
                WHERE id IN (CAST(:c1 AS uuid), CAST(:c2 AS uuid))
                """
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


def test_attacker_cannot_read_the_other_clients_sample(
    lims_app_client, oracle_world, migrated_engine
):
    hidden = _visible_sample_count(
        migrated_engine, oracle_world["attacker"], oracle_world["hidden_sponsor"]
    )
    assert hidden == 0
    response = lims_app_client.get(
        f"/samples/{oracle_world['hidden_sample']}",
        headers=_attacker_headers(oracle_world),
    )
    assert response.status_code == 404, response.text
    assert oracle_world["hidden_sponsor"] not in response.text
    assert oracle_world["hidden_barcode"] not in response.text


def test_receive_unused_sponsor_id_is_created(
    lims_app_client, oracle_world, migrated_engine
):
    """A sponsor id nobody has used is received into the caller's project."""
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    fresh = f"sponsor-{oracle_world['tag']}-brand-new"
    response = _receive(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        barcode=f"tube-{oracle_world['tag']}-brand-new",
        client_sample_id=fresh,
    )
    assert response.status_code == 201, response.text
    assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before + 1
    created = _rows(
        migrated_engine,
        """
        SELECT project_id::text AS project_id
        FROM samples WHERE client_sample_id = :csid
        """,
        {"csid": fresh},
    )
    assert [row["project_id"] for row in created] == [oracle_world["attacker_project"]]


def test_receive_hidden_sponsor_id_matches_unused_id(
    lims_app_client, oracle_world, migrated_engine
):
    """Another client's sponsor id must be receivable, same as an unused id."""
    headers = _attacker_headers(oracle_world)
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    hidden = _receive(
        lims_app_client,
        headers,
        oracle_world,
        barcode=f"tube-{oracle_world['tag']}-fresh-sponsor",
        client_sample_id=oracle_world["hidden_sponsor"],
    )
    assert hidden.status_code == 201, hidden.text
    unused_id = f"sponsor-{oracle_world['tag']}-unused"
    unused = _receive(
        lims_app_client,
        headers,
        oracle_world,
        barcode=f"tube-{oracle_world['tag']}-fresh-unused",
        client_sample_id=unused_id,
    )
    assert unused.status_code == 201, unused.text
    assert hidden.status_code == unused.status_code
    owners = _rows(
        migrated_engine,
        """
        SELECT project_id::text AS project_id
        FROM samples
        WHERE client_sample_id = :csid
        """,
        {"csid": oracle_world["hidden_sponsor"]},
    )
    projects = {row["project_id"] for row in owners}
    assert projects == {
        oracle_world["attacker_project"],
        oracle_world["victim_project"],
    }
    assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before + 2
    victim = _rows(
        migrated_engine,
        """
        SELECT id::text AS id, project_id::text AS project_id, client_sample_id
        FROM samples WHERE id = CAST(:id AS uuid)
        """,
        {"id": oracle_world["hidden_sample"]},
    )
    assert len(victim) == 1
    assert victim[0]["project_id"] == oracle_world["victim_project"]
    assert victim[0]["client_sample_id"] == oracle_world["hidden_sponsor"]


def test_receive_visible_sponsor_id_is_rejected_without_a_second_row(
    lims_app_client, oracle_world, migrated_engine
):
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    response = _receive(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        barcode=f"tube-{oracle_world['tag']}-visible-sponsor",
        client_sample_id=oracle_world["visible_sponsor"],
    )
    assert response.status_code == 409, response.text
    assert "client_sample_id already exists" in response.text
    assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before
    assert (
        _super(
            migrated_engine,
            "SELECT count(*) FROM samples WHERE client_sample_id = :csid",
            {"csid": oracle_world["visible_sponsor"]},
        )
        == 1
    )


def test_receive_hidden_barcode_does_not_name_the_constraint(
    lims_app_client, oracle_world, migrated_engine
):
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    response = _receive(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        barcode=oracle_world["hidden_barcode"],
        client_sample_id=f"sponsor-{oracle_world['tag']}-for-hidden-tube",
    )
    kind = _conflict_text_hides_identifier(response, oracle_world["hidden_barcode"])
    if kind == "created":
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 2
        assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before + 1
    else:
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 1
        assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before
    victim = _super(
        migrated_engine,
        "SELECT name FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": oracle_world["hidden_container"]},
    )
    assert victim == oracle_world["hidden_barcode"]


def test_receive_hidden_additional_barcode_does_not_name_the_constraint(
    lims_app_client, oracle_world, migrated_engine
):
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    fresh = f"tube-{oracle_world['tag']}-primary"
    response = _receive(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        barcode=fresh,
        additional=[oracle_world["hidden_barcode"]],
        client_sample_id=f"sponsor-{oracle_world['tag']}-additional",
    )
    kind = _conflict_text_hides_identifier(
        response, oracle_world["hidden_barcode"], fresh
    )
    if kind == "created":
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 2
        assert _containers_named(migrated_engine, fresh) == 1
    else:
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 1
        assert _containers_named(migrated_engine, fresh) == 0
        assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before


def test_receive_visible_barcode_is_rejected_without_inserting(
    lims_app_client, oracle_world, migrated_engine
):
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    response = _receive(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        barcode=oracle_world["visible_barcode"],
        client_sample_id=f"sponsor-{oracle_world['tag']}-visible-tube",
    )
    assert response.status_code == 409, response.text
    assert oracle_world["visible_barcode"] in response.text
    assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before
    assert _containers_named(migrated_engine, oracle_world["visible_barcode"]) == 1


def test_system_client_technician_is_told_the_sponsor_id_is_visible(
    lims_app_client, oracle_world, migrated_engine
):
    """A system-client technician can open the sample, so the specific conflict is correct."""
    before = _caller_samples(migrated_engine, oracle_world["system_project"])
    response = _receive(
        lims_app_client,
        _headers(oracle_world["system_tech"], oracle_world["system_username"]),
        oracle_world,
        barcode=f"tube-{oracle_world['tag']}-system",
        client_sample_id=oracle_world["hidden_sponsor"],
        project_id=oracle_world["system_project"],
    )
    assert response.status_code == 409, response.text
    assert "client_sample_id already exists" in response.text
    assert _caller_samples(migrated_engine, oracle_world["system_project"]) == before


def test_bulk_accession_hidden_sponsor_id_matches_unused_id(
    lims_app_client, oracle_world, migrated_engine
):
    headers = _attacker_headers(oracle_world)
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    hidden = _bulk(
        lims_app_client,
        headers,
        oracle_world,
        name=f"Orc Bulk Hidden {oracle_world['tag']}",
        barcode=f"tube-{oracle_world['tag']}-bulk-hidden",
        client_sample_id=oracle_world["hidden_sponsor"],
    )
    assert hidden.status_code == 201, hidden.text
    unused = _bulk(
        lims_app_client,
        headers,
        oracle_world,
        name=f"Orc Bulk Unused {oracle_world['tag']}",
        barcode=f"tube-{oracle_world['tag']}-bulk-unused",
        client_sample_id=f"sponsor-{oracle_world['tag']}-bulk-unused",
    )
    assert unused.status_code == 201, unused.text
    assert hidden.status_code == unused.status_code
    assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before + 2
    owners = {
        row["project_id"]
        for row in _rows(
            migrated_engine,
            "SELECT project_id::text AS project_id FROM samples WHERE client_sample_id = :csid",
            {"csid": oracle_world["hidden_sponsor"]},
        )
    }
    assert oracle_world["victim_project"] in owners
    assert oracle_world["attacker_project"] in owners


def test_bulk_accession_visible_sponsor_id_is_rejected(
    lims_app_client, oracle_world, migrated_engine
):
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    response = _bulk(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        name=f"Orc Bulk Visible {oracle_world['tag']}",
        barcode=f"tube-{oracle_world['tag']}-bulk-visible",
        client_sample_id=oracle_world["visible_sponsor"],
    )
    assert response.status_code == 400, response.text
    assert oracle_world["visible_sponsor"] in response.text
    assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before


def test_bulk_accession_hidden_container_name_does_not_name_the_constraint(
    lims_app_client, oracle_world, migrated_engine
):
    before = _caller_samples(migrated_engine, oracle_world["attacker_project"])
    response = _bulk(
        lims_app_client,
        _attacker_headers(oracle_world),
        oracle_world,
        name=f"Orc Bulk Tube {oracle_world['tag']}",
        barcode=oracle_world["hidden_barcode"],
        client_sample_id=f"sponsor-{oracle_world['tag']}-bulk-tube",
    )
    kind = _conflict_text_hides_identifier(response, oracle_world["hidden_barcode"])
    if kind == "created":
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 2
        assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before + 1
    else:
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 1
        assert _caller_samples(migrated_engine, oracle_world["attacker_project"]) == before


def test_container_create_hidden_name_does_not_confirm_another_client(
    lims_app_client, oracle_world, migrated_engine
):
    response = lims_app_client.post(
        "/containers",
        json={
            "name": oracle_world["hidden_barcode"],
            "type_id": oracle_world["tube"],
            "row": 1,
            "column": 1,
        },
        headers=_attacker_headers(oracle_world),
    )
    kind = _conflict_text_hides_identifier(response, oracle_world["hidden_barcode"])
    if kind == "created":
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 2
    else:
        assert _containers_named(migrated_engine, oracle_world["hidden_barcode"]) == 1
    victim = _super(
        migrated_engine,
        "SELECT id::text FROM containers WHERE id = CAST(:id AS uuid)",
        {"id": oracle_world["hidden_container"]},
    )
    assert victim == oracle_world["hidden_container"]
