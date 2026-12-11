"""Creator read of a container after project_users removal.

A project-scoped lab technician creates a container, links a sample, and a
peer who still has the project overwrites the container description and
concentration. An administrator then deletes the technician's project_users
row. Listing and reading containers requires only a signed-in user; the
database role is lims_app, which does not bypass row security.

These tests expect the container metadata to disappear with project access.
They fail while containers_select still matches created_by.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app import database
from app.core.security import create_access_token
from app.database import get_db
from app.main import app

SYSTEM_CLIENT = "00000000-0000-0000-0000-000000000001"
LAB_SETTINGS_ID = "b1a16ae0-0000-4000-8000-000000000001"


def _headers(user_id) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": "project-tech",
            "role": "Lab Technician",
            "permissions": [],
            "pwd_epoch": 0,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _request(engine, user_id, method: str, path: str, body=None, *, raise_server_exceptions: bool = True):
    """One request on a committed lims_app session, same role as the API."""

    def override_get_db():
        connection = engine.connect()
        factory = sessionmaker(bind=connection, autoflush=False)
        event.listen(factory, "after_begin", database._apply_rls_gucs_on_begin)
        session = factory()
        session.execute(text("SET ROLE lims_app"))
        from app.core.lab_time import publish_lab_zone

        publish_lab_zone(session)
        try:
            yield session
        finally:
            session.close()
            connection.execute(text("RESET ROLE"))
            connection.commit()
            connection.close()
            event.remove(factory, "after_begin", database._apply_rls_gucs_on_begin)

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app, raise_server_exceptions=raise_server_exceptions) as client:
            call = getattr(client, method)
            if body is None:
                return call(path, headers=_headers(user_id))
            return call(path, headers=_headers(user_id), json=body)
    finally:
        app.dependency_overrides.clear()


def _scalar(conn, sql, **params):
    return conn.execute(text(sql), params).scalar()


def _as_creator(conn, user_id, sql, params=None):
    conn.execute(text("SET ROLE lims_app"))
    conn.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )
    try:
        return conn.execute(text(sql), params or {})
    finally:
        conn.execute(text("RESET ROLE"))


@pytest.fixture(scope="module")
def removed_creator(migrated_engine):
    """Project-scoped technician, removed after the container holds a sample."""
    suffix = uuid4().hex[:10]
    creator_id = uuid4()
    peer_id = uuid4()
    stranger_id = uuid4()
    client_id = uuid4()
    project_id = uuid4()
    sample_id = uuid4()
    container_name = f"CR8-{suffix}"
    peer_container_name = f"CR8P-{suffix}"
    description = f"peer-wrote-{suffix}"
    sample_name = f"hidden-sample-{suffix}"
    concentration = 88.875
    amount = 12.345
    row = 4
    column = 9

    conn = migrated_engine.connect()
    trans = conn.begin()
    try:
        conn.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
        conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES "
                "IN SCHEMA public TO lims_app"
            )
        )
        role_id = _scalar(conn, "SELECT id FROM roles WHERE name = 'Lab Technician'")
        sample_type = _scalar(
            conn,
            """
            SELECT id FROM list_entries
            WHERE list_id = '55555555-5555-5555-5555-555555555555'
              AND name = 'Blood'
            """,
        )
        sample_status = _scalar(
            conn,
            """
            SELECT id FROM list_entries
            WHERE list_id = '11111111-1111-1111-1111-111111111111'
              AND name = 'Received'
            """,
        )
        project_status = _scalar(
            conn,
            """
            SELECT id FROM list_entries
            WHERE list_id = '33333333-3333-3333-3333-333333333333'
              AND name = 'Active'
            """,
        )
        type_id = _scalar(
            conn,
            "SELECT id FROM container_types WHERE active = true ORDER BY name LIMIT 1",
        )
        if type_id is None:
            type_id = uuid4()
            conn.execute(
                text(
                    """
                    INSERT INTO container_types (
                        id, name, rows, columns, active, created_at, modified_at
                    )
                    VALUES (:id, :name, 8, 12, true, NOW(), NOW())
                    """
                ),
                {"id": type_id, "name": f"CR8-type-{suffix}"},
            )
        previous_zone = _scalar(
            conn,
            "SELECT timezone FROM lab_settings WHERE id = :id",
            id=LAB_SETTINGS_ID,
        )
        conn.execute(
            text("UPDATE lab_settings SET timezone = 'UTC' WHERE id = :id"),
            {"id": LAB_SETTINGS_ID},
        )
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, description, active, billing_info, created_at, modified_at)
                VALUES (:id, :name, '', true, '{}'::jsonb, NOW(), NOW())
                """
            ),
            {"id": client_id, "name": f"CR8-tenant-{suffix}"},
        )
        for user_id, label in (
            (creator_id, "creator"),
            (peer_id, "peer"),
            (stranger_id, "stranger"),
        ):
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
                    "name": f"CR8 {label} {suffix}",
                    "username": f"cr8-{label}-{suffix}",
                    "email": f"cr8-{label}-{suffix}@example.com",
                    "password_hash": "placeholder-not-a-credential",
                    "role_id": role_id,
                    "client_id": client_id,
                },
            )
        conn.execute(
            text(
                """
                INSERT INTO projects (
                    id, name, client_id, status, start_date, active,
                    created_at, modified_at, created_by, modified_by
                )
                VALUES (
                    :id, :name, :client_id, :status, CURRENT_DATE, true,
                    NOW(), NOW(), :user_id, :user_id
                )
                """
            ),
            {
                "id": project_id,
                "name": f"CR8-project-{suffix}",
                "client_id": client_id,
                "status": project_status,
                "user_id": creator_id,
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO project_users (project_id, user_id, granted_at)
                VALUES (:project_id, :creator_id, NOW()), (:project_id, :peer_id, NOW())
                """
            ),
            {
                "project_id": project_id,
                "creator_id": creator_id,
                "peer_id": peer_id,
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
                "name": sample_name,
                "sample_type": sample_type,
                "status": sample_status,
                "project_id": project_id,
                "user_id": creator_id,
            },
        )
        trans.commit()
    except Exception:
        trans.rollback()
        conn.close()
        raise

    assert str(client_id) != SYSTEM_CLIENT

    created = _request(
        migrated_engine,
        creator_id,
        "post",
        "/containers",
        {
            "name": container_name,
            "description": f"creator-sealed-{suffix}",
            "row": row,
            "column": column,
            "concentration": 1.25,
            "amount": amount,
            "type_id": str(type_id),
        },
    )
    assert created.status_code == 201, created.text
    container_id = created.json()["id"]
    assert created.json()["created_by"] == str(creator_id)

    linked = _request(
        migrated_engine,
        creator_id,
        "post",
        f"/containers/{container_id}/contents",
        {
            "container_id": container_id,
            "sample_id": str(sample_id),
            "concentration": 2.5,
            "amount": 1.0,
        },
    )
    assert linked.status_code == 200, linked.text

    peer_created = _request(
        migrated_engine,
        peer_id,
        "post",
        "/containers",
        {
            "name": peer_container_name,
            "description": f"peer-sealed-{suffix}",
            "row": 1,
            "column": 1,
            "concentration": 0.5,
            "amount": 0.5,
            "type_id": str(type_id),
        },
    )
    assert peer_created.status_code == 201, peer_created.text
    peer_container_id = peer_created.json()["id"]
    peer_linked = _request(
        migrated_engine,
        peer_id,
        "post",
        f"/containers/{peer_container_id}/contents",
        {
            "container_id": peer_container_id,
            "sample_id": str(sample_id),
            "amount": 0.25,
        },
    )
    assert peer_linked.status_code == 200, peer_linked.text

    rewritten = _request(
        migrated_engine,
        peer_id,
        "patch",
        f"/containers/{container_id}",
        {"description": description, "concentration": concentration},
    )
    assert rewritten.status_code == 200, rewritten.text

    visible = _request(migrated_engine, creator_id, "get", "/containers")
    assert visible.status_code == 200, visible.text
    own = [row for row in visible.json() if row["id"] == container_id]
    assert own, visible.text
    assert own[0]["description"] == description
    assert float(own[0]["concentration"]) == pytest.approx(concentration)
    assert float(own[0]["amount"]) == pytest.approx(amount)
    assert own[0]["row"] == row
    assert own[0]["column"] == column
    assert sample_name in visible.text

    with migrated_engine.begin() as admin:
        admin.execute(
            text(
                "DELETE FROM project_users WHERE project_id = :project_id AND user_id = :user_id"
            ),
            {"project_id": project_id, "user_id": creator_id},
        )
        admin.execute(text("SET ROLE lims_app"))
        admin.execute(
            text("SELECT set_config('app.current_user_id', :user_id, true)"),
            {"user_id": str(creator_id)},
        )
        still_assigned = admin.execute(
            text("SELECT has_project_access(CAST(:project_id AS uuid))"),
            {"project_id": str(project_id)},
        ).scalar()
        admin.execute(text("RESET ROLE"))
    assert still_assigned is False

    world = {
        "engine": migrated_engine,
        "creator_id": creator_id,
        "peer_id": peer_id,
        "stranger_id": stranger_id,
        "project_id": project_id,
        "sample_id": sample_id,
        "sample_name": sample_name,
        "container_id": container_id,
        "container_name": container_name,
        "description": description,
        "concentration": concentration,
        "amount": amount,
        "row": row,
        "column": column,
        "peer_container_id": peer_container_id,
        "peer_container_name": peer_container_name,
        "type_id": type_id,
        "client_id": client_id,
        "previous_zone": previous_zone,
    }
    yield world

    with migrated_engine.begin() as cleanup:
        cleanup.execute(text("RESET ROLE"))
        cleanup.execute(
            text("DELETE FROM contents WHERE sample_id = :sample_id"),
            {"sample_id": sample_id},
        )
        cleanup.execute(
            text("DELETE FROM containers WHERE id IN (:own, :peer) OR created_by = :creator"),
            {"own": container_id, "peer": peer_container_id, "creator": creator_id},
        )
        cleanup.execute(
            text("DELETE FROM samples WHERE id = :sample_id"),
            {"sample_id": sample_id},
        )
        cleanup.execute(
            text("DELETE FROM project_users WHERE project_id = :project_id"),
            {"project_id": project_id},
        )
        cleanup.execute(
            text("DELETE FROM projects WHERE id = :project_id"),
            {"project_id": project_id},
        )
        cleanup.execute(
            text("DELETE FROM users WHERE id IN (:creator, :peer, :stranger)"),
            {"creator": creator_id, "peer": peer_id, "stranger": stranger_id},
        )
        cleanup.execute(
            text("DELETE FROM clients WHERE id = :client_id"),
            {"client_id": client_id},
        )
        cleanup.execute(
            text("UPDATE lab_settings SET timezone = :zone WHERE id = :id"),
            {"zone": previous_zone, "id": LAB_SETTINGS_ID},
        )
    conn.close()


def _stored_container(engine, container_id) -> tuple:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                """
                SELECT name, description, concentration, amount, row, "column"
                FROM containers WHERE id = :id
                """
            ),
            {"id": container_id},
        ).one()
    return row


def test_removed_creator_list_hides_container_metadata(removed_creator):
    world = removed_creator
    response = _request(world["engine"], world["creator_id"], "get", "/containers")
    assert response.status_code == 200, response.text
    leaked = [row for row in response.json() if row["id"] == world["container_id"]]
    assert leaked == []
    assert world["container_name"] not in response.text
    assert world["description"] not in response.text
    assert world["sample_name"] not in response.text
    assert str(world["sample_id"]) not in response.text


def test_removed_creator_get_by_id_hides_container(removed_creator):
    world = removed_creator
    response = _request(
        world["engine"],
        world["creator_id"],
        "get",
        f"/containers/{world['container_id']}",
    )
    assert response.status_code in (403, 404), response.text
    assert world["container_name"] not in response.text
    assert world["description"] not in response.text
    assert world["sample_name"] not in response.text


def test_removed_creator_contents_route_hides_container(removed_creator):
    world = removed_creator
    response = _request(
        world["engine"],
        world["creator_id"],
        "get",
        f"/containers/{world['container_id']}/contents",
    )
    assert response.status_code in (403, 404), response.text
    assert world["sample_name"] not in response.text
    assert str(world["sample_id"]) not in response.text


def test_removed_creator_patch_does_not_return_or_change_container(removed_creator):
    world = removed_creator
    before = _stored_container(world["engine"], world["container_id"])
    try:
        response = _request(
            world["engine"],
            world["creator_id"],
            "patch",
            f"/containers/{world['container_id']}",
            {"description": f"rewritten-{world['container_id']}", "concentration": 99.9},
            raise_server_exceptions=False,
        )
        after = _stored_container(world["engine"], world["container_id"])
        assert after == before
        assert response.status_code in (403, 404), response.text
        assert world["container_name"] not in response.text
        assert world["description"] not in response.text
    finally:
        with world["engine"].begin() as restore:
            restore.execute(text("RESET ROLE"))
            restore.execute(
                text(
                    """
                    UPDATE containers
                    SET description = :description,
                        concentration = :concentration,
                        amount = :amount,
                        row = :row,
                        "column" = :column
                    WHERE id = :id
                    """
                ),
                {
                    "description": before.description,
                    "concentration": before.concentration,
                    "amount": before.amount,
                    "row": before.row,
                    "column": before.column,
                    "id": world["container_id"],
                },
            )


def test_removed_creator_update_and_delete_match_zero_rows(removed_creator):
    """Update and delete policies are the same authorization as the routes.

    There is no HTTP DELETE for containers. The statement runs as lims_app,
    the role the API uses, and the transaction is rolled back either way.
    """
    world = removed_creator
    engine = world["engine"]
    conn = engine.connect()
    trans = conn.begin()
    try:
        updated = _as_creator(
            conn,
            world["creator_id"],
            """
            UPDATE containers
            SET description = 'policy-update', concentration = 99.9
            WHERE id = :id
            """,
            {"id": world["container_id"]},
        )
        deleted = _as_creator(
            conn,
            world["creator_id"],
            "DELETE FROM containers WHERE id = :id",
            {"id": world["container_id"]},
        )
        assert updated.rowcount == 0
        assert deleted.rowcount == 0
    finally:
        trans.rollback()
        conn.close()


def test_peer_with_project_access_still_sees_container_and_sample(removed_creator):
    world = removed_creator
    response = _request(world["engine"], world["peer_id"], "get", "/containers")
    assert response.status_code == 200, response.text
    own = [row for row in response.json() if row["id"] == world["container_id"]]
    assert len(own) == 1
    assert own[0]["name"] == world["container_name"]
    assert own[0]["description"] == world["description"]
    assert float(own[0]["concentration"]) == pytest.approx(world["concentration"])
    assert float(own[0]["amount"]) == pytest.approx(world["amount"])
    assert own[0]["row"] == world["row"]
    assert own[0]["column"] == world["column"]
    assert world["sample_name"] in response.text


def test_stranger_and_removed_creator_do_not_see_peer_container(removed_creator):
    world = removed_creator
    for user_id in (world["creator_id"], world["stranger_id"]):
        response = _request(world["engine"], user_id, "get", "/containers")
        assert response.status_code == 200, response.text
        ids = {row["id"] for row in response.json()}
        assert world["peer_container_id"] not in ids
        assert world["peer_container_name"] not in response.text


def test_removed_creator_cannot_select_a_container_they_just_inserted(removed_creator):
    """Insert may still record created_by. Select must not return that row.

    The statement is rolled back. There is no project_users row for this user.
    """
    world = removed_creator
    new_id = uuid4()
    conn = world["engine"].connect()
    trans = conn.begin()
    try:
        _as_creator(
            conn,
            world["creator_id"],
            """
            INSERT INTO containers (
                id, name, description, active, type_id, created_by, modified_by,
                "row", "column", concentration, amount, created_at, modified_at
            )
            VALUES (
                :id, :name, 'insert-only', true, :type_id, :actor_id, :actor_id,
                1, 1, 0.1, 0.1, NOW(), NOW()
            )
            """,
            {
                "id": str(new_id),
                "name": f"CR8-new-{new_id.hex[:8]}",
                "type_id": str(world["type_id"]),
                "actor_id": str(world["creator_id"]),
            },
        )
        hidden = _as_creator(
            conn,
            world["creator_id"],
            "SELECT description, concentration, amount FROM containers WHERE id = :id",
            {"id": str(new_id)},
        ).first()
        assert hidden is None
    finally:
        trans.rollback()
        conn.close()
