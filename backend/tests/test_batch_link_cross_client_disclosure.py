"""Other sponsors' batch links must not ride along on a shared batch.

A batch is visible when the caller can access any one sample on it. The
junction row stores the container id, plate position, and notes, and that
table has no row policy. The single-batch read drops links whose containers
this session cannot read. The list, the batch update, the status update, and
batch result entry copy every junction row into the response.

These tests speak as lims_app, the role the API uses, so FORCE ROW LEVEL
SECURITY applies. They fail while a response still contains a container the
same caller cannot read, and they pass once every one of those responses is
limited to containers the caller can read.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.lab_time import publish_lab_zone, remember_lab_zone
from app.core.security import create_access_token, get_password_hash
from app.database import get_db
from app.main import app
from models.lab_setting import LAB_SETTINGS_ID

SYSTEM_CLIENT_ID = "00000000-0000-0000-0000-000000000001"


def _scalar(conn, sql, **params):
    return conn.execute(text(sql), params).scalar()


def _headers(user_id, username: str, role: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": role,
            "permissions": [],
            "pwd_epoch": 0,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _role_permissions(conn, role_name: str) -> set:
    rows = conn.execute(
        text(
            """
            SELECT p.name
            FROM permissions p
            JOIN role_permissions rp ON rp.permission_id = p.id
            JOIN roles r ON r.id = rp.role_id
            WHERE r.name = :role_name
            """
        ),
        {"role_name": role_name},
    ).fetchall()
    return {row[0] for row in rows}


@pytest.fixture
def lims_app_client(migrated_engine):
    """One request transaction as lims_app. Rollback drops anything it wrote."""

    def override_get_db():
        connection = migrated_engine.connect()
        transaction = connection.begin()
        Session = sessionmaker(
            bind=connection,
            join_transaction_mode="create_savepoint",
        )
        session = Session()
        session.execute(text("SET ROLE lims_app"))
        session.execute(
            text("UPDATE lab_settings SET timezone = 'UTC' WHERE id = :id"),
            {"id": LAB_SETTINGS_ID},
        )
        publish_lab_zone(session)
        remember_lab_zone("UTC")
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


def _insert_sponsor(conn, suffix: str, label: str) -> dict:
    client_id = uuid4()
    user_id = uuid4()
    project_id = uuid4()
    sample_id = uuid4()
    container_id = uuid4()
    type_id = uuid4()
    client_role = _scalar(conn, "SELECT id FROM roles WHERE name = 'Client'")
    sample_status = _scalar(
        conn,
        """
        SELECT id FROM list_entries
        WHERE list_id = '11111111-1111-1111-1111-111111111111' AND name = 'Received'
        """,
    )
    project_status = _scalar(
        conn,
        """
        SELECT id FROM list_entries
        WHERE list_id = '33333333-3333-3333-3333-333333333333' AND name = 'Active'
        """,
    )
    sample_type = _scalar(
        conn,
        """
        SELECT id FROM list_entries
        WHERE list_id = '55555555-5555-5555-5555-555555555555' AND name = 'Blood'
        """,
    )
    client_name = f"{label}-sponsor-{suffix}"
    container_name = f"{label}-tube-{suffix}"
    conn.execute(
        text(
            """
            INSERT INTO clients (id, name, description, active, billing_info, created_at, modified_at)
            VALUES (:id, :name, '', true, '{}'::jsonb, NOW(), NOW())
            """
        ),
        {"id": client_id, "name": client_name},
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
            "name": f"{label}-user-{suffix}",
            "username": f"{label}-user-{suffix}",
            "email": f"{label}-user-{suffix}@example.com",
            "password_hash": get_password_hash("placeholder"),
            "role_id": client_role,
            "client_id": client_id,
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO projects (
                id, name, client_id, status, start_date, active, created_at, modified_at,
                created_by, modified_by
            )
            VALUES (
                :id, :name, :client_id, :status, NOW(), true, NOW(), NOW(), :user_id, :user_id
            )
            """
        ),
        {
            "id": project_id,
            "name": f"{label}-project-{suffix}",
            "client_id": client_id,
            "status": project_status,
            "user_id": user_id,
        },
    )
    conn.execute(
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
            "name": f"{label}-sample-{suffix}",
            "sample_type": sample_type,
            "status": sample_status,
            "project_id": project_id,
            "user_id": user_id,
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO container_types (
                id, name, rows, columns, active, created_at, modified_at, created_by, modified_by
            )
            VALUES (:id, :name, 8, 12, true, NOW(), NOW(), :user_id, :user_id)
            """
        ),
        {"id": type_id, "name": f"{label}-type-{suffix}", "user_id": user_id},
    )
    conn.execute(
        text(
            """
            INSERT INTO containers (
                id, name, row, "column", type_id, concentration, active,
                created_at, modified_at, created_by, modified_by
            )
            VALUES (
                :id, :name, 1, 1, :type_id, :concentration, true,
                NOW(), NOW(), :user_id, :user_id
            )
            """
        ),
        {
            "id": container_id,
            "name": container_name,
            "type_id": type_id,
            "concentration": 1.25 if label == "visible" else 8.765432,
            "user_id": user_id,
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO contents (container_id, sample_id)
            VALUES (:container_id, :sample_id)
            """
        ),
        {"container_id": container_id, "sample_id": sample_id},
    )
    return {
        "client_id": client_id,
        "client_name": client_name,
        "user_id": user_id,
        "project_id": project_id,
        "sample_id": sample_id,
        "sample_name": f"{label}-sample-{suffix}",
        "container_id": container_id,
        "container_name": container_name,
        "type_id": type_id,
        "concentration": "1.250000" if label == "visible" else "8.765432",
    }


def _cleanup(conn, world: dict) -> None:
    visible = world["visible"]
    hidden = world["hidden"]
    tech_id = world["tech_id"]
    client_ids = [visible["client_id"], hidden["client_id"]]
    user_ids = [visible["user_id"], hidden["user_id"], tech_id]
    container_ids = [visible["container_id"], hidden["container_id"]]
    conn.execute(
        text("DELETE FROM result_entries WHERE test_id = :test_id"),
        {"test_id": world["test_id"]},
    )
    conn.execute(
        text("DELETE FROM results WHERE test_id = :test_id"),
        {"test_id": world["test_id"]},
    )
    conn.execute(
        text("DELETE FROM analysis_analytes WHERE analysis_id = :analysis_id"),
        {"analysis_id": world["analysis_id"]},
    )
    conn.execute(text("DELETE FROM tests WHERE id = :id"), {"id": world["test_id"]})
    conn.execute(
        text("DELETE FROM entries WHERE lims_run_id = :id"),
        {"id": world["lims_run_id"]},
    )
    conn.execute(
        text("DELETE FROM lims_runs WHERE id = :id"),
        {"id": world["lims_run_id"]},
    )
    conn.execute(
        text("DELETE FROM analyses WHERE id = :id"),
        {"id": world["analysis_id"]},
    )
    conn.execute(text("DELETE FROM analytes WHERE id = :id"), {"id": world["analyte_id"]})
    conn.execute(
        text("DELETE FROM batch_containers WHERE batch_id = :id"),
        {"id": world["batch_id"]},
    )
    conn.execute(text("DELETE FROM batches WHERE id = :id"), {"id": world["batch_id"]})
    conn.execute(
        text("DELETE FROM contents WHERE container_id = ANY(:ids)"),
        {"ids": container_ids},
    )
    conn.execute(
        text("DELETE FROM containers WHERE id = ANY(:ids)"),
        {"ids": container_ids},
    )
    conn.execute(
        text("DELETE FROM container_types WHERE id = ANY(:ids)"),
        {"ids": [visible["type_id"], hidden["type_id"]]},
    )
    conn.execute(
        text("DELETE FROM samples WHERE id = ANY(:ids)"),
        {"ids": [visible["sample_id"], hidden["sample_id"]]},
    )
    conn.execute(
        text("DELETE FROM project_users WHERE user_id = :user_id"),
        {"user_id": tech_id},
    )
    conn.execute(
        text("DELETE FROM projects WHERE id = ANY(:ids)"),
        {"ids": [visible["project_id"], hidden["project_id"]]},
    )
    conn.execute(
        text(
            "DELETE FROM schema_privileges WHERE client_id = ANY(:ids) "
            "OR table_id IN (SELECT id FROM schema_tables WHERE client_id = ANY(:ids)) "
            "OR column_id IN (SELECT id FROM schema_columns WHERE client_id = ANY(:ids))"
        ),
        {"ids": client_ids},
    )
    conn.execute(
        text("DELETE FROM schema_layout_fields WHERE client_id = ANY(:ids)"),
        {"ids": client_ids},
    )
    conn.execute(
        text("DELETE FROM schema_layouts WHERE client_id = ANY(:ids)"),
        {"ids": client_ids},
    )
    conn.execute(
        text("DELETE FROM ui_schema_ddl_log WHERE client_id = ANY(:ids)"),
        {"ids": client_ids},
    )
    conn.execute(
        text("DELETE FROM schema_changes WHERE client_id = ANY(:ids)"),
        {"ids": client_ids},
    )
    conn.execute(
        text(
            "DELETE FROM schema_relations WHERE client_id = ANY(:ids) "
            "OR from_table_id IN (SELECT id FROM schema_tables WHERE client_id = ANY(:ids)) "
            "OR to_table_id IN (SELECT id FROM schema_tables WHERE client_id = ANY(:ids))"
        ),
        {"ids": client_ids},
    )
    conn.execute(
        text("DELETE FROM schema_columns WHERE client_id = ANY(:ids)"),
        {"ids": client_ids},
    )
    conn.execute(
        text("DELETE FROM schema_tables WHERE client_id = ANY(:ids)"),
        {"ids": client_ids},
    )
    conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": user_ids})
    conn.execute(text("DELETE FROM clients WHERE id = ANY(:ids)"), {"ids": client_ids})


@pytest.fixture(scope="module")
def shared_batch(migrated_engine):
    """One plate holding one container from each of two sponsors.

    The portal user is a Client of the first sponsor. The technician is a
    Lab Technician of that same sponsor, assigned only to that sponsor's
    project. Neither is the System client, so container policies hide the
    other sponsor's tube.
    """
    suffix = uuid4().hex[:8]
    conn = migrated_engine.connect()
    trans = conn.begin()
    tech_id = uuid4()
    try:
        conn.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lims_app"
            )
        )
        visible = _insert_sponsor(conn, suffix, "visible")
        hidden = _insert_sponsor(conn, suffix, "hidden")
        tech_role = _scalar(conn, "SELECT id FROM roles WHERE name = 'Lab Technician'")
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
                "id": tech_id,
                "name": f"tech-{suffix}",
                "username": f"tech-{suffix}",
                "email": f"tech-{suffix}@example.com",
                "password_hash": get_password_hash("placeholder"),
                "role_id": tech_role,
                "client_id": visible["client_id"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO project_users (project_id, user_id, granted_at, granted_by)
                VALUES (:project_id, :user_id, NOW(), :user_id)
                """
            ),
            {"project_id": visible["project_id"], "user_id": tech_id},
        )
        batch_id = uuid4()
        batch_status = _scalar(
            conn,
            """
            SELECT id FROM list_entries
            WHERE list_id = '44444444-4444-4444-4444-444444444444' AND name = 'Created'
            """,
        )
        in_process = _scalar(
            conn,
            """
            SELECT id FROM list_entries
            WHERE list_id = '44444444-4444-4444-4444-444444444444' AND name = 'In Process'
            """,
        )
        test_status = _scalar(
            conn,
            """
            SELECT id FROM list_entries
            WHERE list_id = '22222222-2222-2222-2222-222222222222' AND name = 'In Process'
            """,
        )
        analysis_id = uuid4()
        analyte_id = uuid4()
        test_id = uuid4()
        lims_run_id = uuid4()
        visible_position = f"A1-{suffix}"
        hidden_position = f"H12-{suffix}"
        visible_notes = f"visible-plate-note-{suffix}"
        hidden_notes = f"hidden-plate-note-{suffix}"
        conn.execute(
            text(
                """
                INSERT INTO batches (
                    id, name, description, status, active,
                    created_at, modified_at, created_by, modified_by
                )
                VALUES (
                    :id, :name, 'two sponsors on one plate', :status, true,
                    NOW(), NOW(), :user_id, :user_id
                )
                """
            ),
            {
                "id": batch_id,
                "name": f"shared-plate-{suffix}",
                "status": batch_status,
                "user_id": visible["user_id"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO batch_containers (batch_id, container_id, position, notes)
                VALUES
                    (:batch_id, :visible_id, :visible_position, :visible_notes),
                    (:batch_id, :hidden_id, :hidden_position, :hidden_notes)
                """
            ),
            {
                "batch_id": batch_id,
                "visible_id": visible["container_id"],
                "hidden_id": hidden["container_id"],
                "visible_position": visible_position,
                "hidden_position": hidden_position,
                "visible_notes": visible_notes,
                "hidden_notes": hidden_notes,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO analyses (
                    id, name, active, created_at, modified_at, created_by, modified_by
                )
                VALUES (:id, :name, true, NOW(), NOW(), :user_id, :user_id)
                """
            ),
            {
                "id": analysis_id,
                "name": f"shared-assay-{suffix}",
                "user_id": visible["user_id"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO analytes (
                    id, name, active, created_at, modified_at, created_by, modified_by
                )
                VALUES (:id, :name, true, NOW(), NOW(), :user_id, :user_id)
                """
            ),
            {
                "id": analyte_id,
                "name": f"shared-analyte-{suffix}",
                "user_id": visible["user_id"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO analysis_analytes (
                    analysis_id, analyte_id, data_type, is_required
                )
                VALUES (:analysis_id, :analyte_id, 'text', false)
                """
            ),
            {"analysis_id": analysis_id, "analyte_id": analyte_id},
        )
        # Results are entered on a LIMS run (tests.lims_run_id). The run lets
        # this check reach batch-link filtering instead of the run requirement.
        conn.execute(
            text(
                """
                INSERT INTO lims_runs (
                    id, name, status, analysis_id, created_by, modified_by
                )
                VALUES (
                    :id, :name, 'running', :analysis_id, :user_id, :user_id
                )
                """
            ),
            {
                "id": lims_run_id,
                "name": f"shared-run-{suffix}",
                "analysis_id": analysis_id,
                "user_id": visible["user_id"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO tests (
                    id, name, sample_id, analysis_id, status, active,
                    lims_run_id, created_at, modified_at, created_by, modified_by
                )
                VALUES (
                    :id, :name, :sample_id, :analysis_id, :status, true,
                    :lims_run_id, NOW(), NOW(), :user_id, :user_id
                )
                """
            ),
            {
                "id": test_id,
                "name": f"shared-test-{suffix}",
                "sample_id": visible["sample_id"],
                "analysis_id": analysis_id,
                "status": test_status,
                "lims_run_id": lims_run_id,
                "user_id": visible["user_id"],
            },
        )
        app_flags = conn.execute(
            text(
                """
                SELECT rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = 'lims_app'
                """
            )
        ).one()
        link_rls = conn.execute(
            text(
                """
                SELECT c.relrowsecurity
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public' AND c.relname = 'batch_containers'
                """
            )
        ).scalar()
        trans.commit()
    except Exception:
        trans.rollback()
        conn.close()
        raise

    world = {
        "suffix": suffix,
        "visible": visible,
        "hidden": hidden,
        "tech_id": tech_id,
        "batch_id": batch_id,
        "batch_name": f"shared-plate-{suffix}",
        "in_process_status": in_process,
        "analysis_id": analysis_id,
        "analyte_id": analyte_id,
        "test_id": test_id,
        "lims_run_id": lims_run_id,
        "visible_position": visible_position,
        "hidden_position": hidden_position,
        "visible_notes": visible_notes,
        "hidden_notes": hidden_notes,
        "lims_app_super": app_flags[0],
        "lims_app_bypass": app_flags[1],
        "link_rls": link_rls,
        "client_permissions": _role_permissions(conn, "Client"),
        "tech_permissions": _role_permissions(conn, "Lab Technician"),
    }
    try:
        yield world
    finally:
        cleanup = migrated_engine.connect()
        done = cleanup.begin()
        try:
            _cleanup(cleanup, world)
            done.commit()
        except Exception:
            done.rollback()
            raise
        finally:
            cleanup.close()
        conn.close()


def _hidden_markers(world: dict) -> tuple:
    hidden = world["hidden"]
    return (
        str(hidden["container_id"]),
        world["hidden_position"],
        world["hidden_notes"],
        hidden["container_name"],
        hidden["concentration"],
        hidden["sample_name"],
        hidden["client_name"],
    )


def _assert_no_hidden(body: str, world: dict) -> None:
    for marker in _hidden_markers(world):
        assert marker not in body, marker


def _readable_container_ids(client, headers, world: dict) -> set:
    """Containers this caller can read. The hidden tube must stay unreadable."""
    visible_id = str(world["visible"]["container_id"])
    hidden_id = str(world["hidden"]["container_id"])
    own = client.get(f"/containers/{visible_id}", headers=headers)
    assert own.status_code == 200, own.text
    assert own.json()["name"] == world["visible"]["container_name"]
    hidden = client.get(f"/containers/{hidden_id}", headers=headers)
    assert hidden.status_code == 404, hidden.text
    _assert_no_hidden(hidden.text, world)
    return {visible_id}


def _assert_links_match_readable_containers(containers: list, readable: set, world: dict) -> None:
    returned = {row["container_id"] for row in containers}
    assert returned == readable
    by_id = {row["container_id"]: row for row in containers}
    own = by_id[str(world["visible"]["container_id"])]
    assert own["position"] == world["visible_position"]
    assert own["notes"] == world["visible_notes"]
    assert own["name"] == world["visible"]["container_name"]


def _listed_shared_batch(client, headers, world: dict) -> dict:
    batch_id = str(world["batch_id"])
    found = None
    page = 1
    while page <= 50:
        response = client.get(
            "/batches",
            headers=headers,
            params={"page": page, "size": 100},
        )
        assert response.status_code == 200, response.text
        _assert_no_hidden(response.text, world)
        body = response.json()
        for batch in body["batches"]:
            if batch["id"] == batch_id:
                found = batch
        if page >= body["pages"] or not body["batches"]:
            break
        page += 1
    assert found is not None, "shared batch was not listed"
    return found


def _portal_headers(world: dict) -> dict:
    return _headers(world["visible"]["user_id"], f"portal-{world['suffix']}", "Client")


def _tech_headers(world: dict) -> dict:
    return _headers(world["tech_id"], f"tech-{world['suffix']}", "Lab Technician")


def test_runtime_role_does_not_bypass_row_security(shared_batch):
    assert shared_batch["lims_app_super"] is False
    assert shared_batch["lims_app_bypass"] is False
    assert "batch:read" in shared_batch["client_permissions"]
    assert "batch:update" not in shared_batch["client_permissions"]
    assert "result:enter" not in shared_batch["client_permissions"]
    for name in ("batch:read", "batch:update", "result:enter"):
        assert name in shared_batch["tech_permissions"]
    assert str(shared_batch["visible"]["client_id"]) != SYSTEM_CLIENT_ID
    assert str(shared_batch["hidden"]["client_id"]) != SYSTEM_CLIENT_ID


def test_client_batch_detail_keeps_only_readable_links(lims_app_client, shared_batch):
    headers = _portal_headers(shared_batch)
    readable = _readable_container_ids(lims_app_client, headers, shared_batch)
    response = lims_app_client.get(
        f"/batches/{shared_batch['batch_id']}",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    _assert_no_hidden(response.text, shared_batch)
    _assert_links_match_readable_containers(
        response.json()["containers"], readable, shared_batch
    )


def test_client_batch_list_keeps_only_readable_links(lims_app_client, shared_batch):
    headers = _portal_headers(shared_batch)
    readable = _readable_container_ids(lims_app_client, headers, shared_batch)
    batch = _listed_shared_batch(lims_app_client, headers, shared_batch)
    _assert_links_match_readable_containers(batch["containers"], readable, shared_batch)


def test_project_technician_batch_list_keeps_only_readable_links(
    lims_app_client, shared_batch
):
    headers = _tech_headers(shared_batch)
    readable = _readable_container_ids(lims_app_client, headers, shared_batch)
    batch = _listed_shared_batch(lims_app_client, headers, shared_batch)
    _assert_links_match_readable_containers(batch["containers"], readable, shared_batch)


def test_project_technician_batch_update_keeps_only_readable_links(
    lims_app_client, shared_batch
):
    headers = _tech_headers(shared_batch)
    readable = _readable_container_ids(lims_app_client, headers, shared_batch)
    response = lims_app_client.patch(
        f"/batches/{shared_batch['batch_id']}",
        headers=headers,
        json={"description": f"edited-{shared_batch['suffix']}"},
    )
    assert response.status_code == 200, response.text
    _assert_no_hidden(response.text, shared_batch)
    body = response.json()
    assert body["description"] == f"edited-{shared_batch['suffix']}"
    _assert_links_match_readable_containers(body["containers"], readable, shared_batch)


def test_project_technician_status_update_keeps_only_readable_links(
    lims_app_client, shared_batch
):
    headers = _tech_headers(shared_batch)
    readable = _readable_container_ids(lims_app_client, headers, shared_batch)
    response = lims_app_client.patch(
        f"/batches/{shared_batch['batch_id']}/status",
        headers=headers,
        params={"status_id": str(shared_batch["in_process_status"])},
    )
    assert response.status_code == 200, response.text
    _assert_no_hidden(response.text, shared_batch)
    body = response.json()
    assert body["status"] == str(shared_batch["in_process_status"])
    _assert_links_match_readable_containers(body["containers"], readable, shared_batch)


def test_project_technician_batch_results_keep_only_readable_links(
    lims_app_client, shared_batch
):
    headers = _tech_headers(shared_batch)
    readable = _readable_container_ids(lims_app_client, headers, shared_batch)
    response = lims_app_client.post(
        "/results/batch",
        headers=headers,
        json={
            "batch_id": str(shared_batch["batch_id"]),
            "results": [
                {
                    "test_id": str(shared_batch["test_id"]),
                    "entry_date": "2020-01-15T00:00:00",
                    "analyte_results": [
                        {
                            "analyte_id": str(shared_batch["analyte_id"]),
                            "raw_result": "present",
                            "reported_result": "present",
                        }
                    ],
                }
            ],
        },
    )
    assert response.status_code == 200, response.text
    _assert_no_hidden(response.text, shared_batch)
    _assert_links_match_readable_containers(
        response.json()["containers"], readable, shared_batch
    )
