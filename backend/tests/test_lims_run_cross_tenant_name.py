"""Cross-tenant lab run names must not collide or disclose existence.

A lab technician who is not an administrator can already call
POST /v1/lims-runs, PATCH /v1/lims-runs/{id}, and POST /v1/lims-runs/{id}/rerun.
Row-level security on lims_runs hides runs created by another client, but
uq_lims_runs_name is global. These tests state the safe behavior: a name the
caller cannot see is available, both clients can store it, and a name the
caller can see is still rejected. They fail while the global unique constraint
rejects the hidden row.

The hidden run is committed before the request. Looking the name up again
with the same filtered query still misses that row, so a fix that only
repeats the check still fails these tests.

Covered:
- POST /v1/lims-runs (create_run)
- PATCH /v1/lims-runs/{id} when the body changes name (update_run)
- POST /v1/lims-runs/{id}/rerun (create_rerun / _unique_run_name)
- A system-client lab technician, who is not an administrator

Not covered, because they are the same statements or a different actor:
- Lab Manager. The route uses require_experiment_manage and the policy uses
  has_experiment_access(), which already returns true for this Lab Technician.
- Administrator. is_admin() is allowed to read every client's runs.
- Creating a run that also sends experiment_template_id. That check runs in
  create_run only after the name lookup, then uses the same insert.
- PATCH that sends instrument_type_id. That is rejected before the name check.

Run from backend/:

    pytest tests/test_lims_run_cross_tenant_name.py -q
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.orm import sessionmaker

from app.core.security import create_access_token
from app.database import get_db
from app.main import app


SYSTEM_CLIENT_ID = "00000000-0000-0000-0000-000000000001"


def _headers(user_id, username: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": "Lab Technician",
            "permissions": ["experiment:manage"],
            "pwd_epoch": 0,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _grant_lims_app(conn) -> None:
    conn.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
    conn.execute(
        text(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lims_app"
        )
    )
    conn.execute(text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lims_app"))
    conn.execute(text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app"))


def _role_id(conn, name: str):
    return conn.execute(
        text("SELECT id FROM roles WHERE name = :name"),
        {"name": name},
    ).scalar_one()


def _insert_user(conn, *, role_id, client_id, username: str, email: str, display: str):
    user_id = uuid4()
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
            "id": user_id,
            "name": display,
            "username": username,
            "email": email,
            "password_hash": "placeholder",
            "role_id": role_id,
            "client_id": client_id,
        },
    )
    return user_id


@pytest.fixture(scope="module")
def name_world(migrated_engine):
    """Two client orgs plus a system-client lab technician, and one analysis."""
    tag = uuid4().hex[:10]
    conn = migrated_engine.connect()
    trans = conn.begin()
    try:
        _grant_lims_app(conn)
        flags = conn.execute(
            text(
                """
                SELECT rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = 'lims_app'
                """
            )
        ).one()
        assert flags[0] is False
        assert flags[1] is False
        tech_role = _role_id(conn, "Lab Technician")
        granted = conn.execute(
            text(
                """
                SELECT 1
                FROM role_permissions rp
                JOIN permissions p ON p.id = rp.permission_id
                WHERE rp.role_id = :role_id AND p.name = 'experiment:manage'
                """
            ),
            {"role_id": tech_role},
        ).scalar()
        assert granted == 1

        client_a = uuid4()
        client_b = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, active, billing_info)
                VALUES
                    (:a, :a_name, true, '{}'::jsonb),
                    (:b, :b_name, true, '{}'::jsonb)
                """
            ),
            {
                "a": client_a,
                "b": client_b,
                "a_name": f"RunNameClientA{tag}",
                "b_name": f"RunNameClientB{tag}",
            },
        )
        attacker = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_a,
            username=f"run-a-{tag}",
            email=f"run-a-{tag}@example.com",
            display=f"RunTechA{tag}",
        )
        victim = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_b,
            username=f"run-b-{tag}",
            email=f"run-b-{tag}@example.com",
            display=f"RunTechB{tag}",
        )
        system_tech = _insert_user(
            conn,
            role_id=tech_role,
            client_id=SYSTEM_CLIENT_ID,
            username=f"run-sys-{tag}",
            email=f"run-sys-{tag}@example.com",
            display=f"RunTechSys{tag}",
        )
        analysis_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO analyses (id, name, active, created_by, modified_by)
                VALUES (:id, :name, true, :user_id, :user_id)
                """
            ),
            {
                "id": analysis_id,
                "name": f"RunNameAnalysis{tag}",
                "user_id": attacker,
            },
        )
        trans.commit()
    except Exception:
        trans.rollback()
        raise
    finally:
        conn.close()

    world = {
        "tag": tag,
        "attacker": attacker,
        "attacker_username": f"run-a-{tag}",
        "attacker_client": str(client_a),
        "victim": victim,
        "victim_username": f"run-b-{tag}",
        "victim_client": str(client_b),
        "system_tech": system_tech,
        "system_username": f"run-sys-{tag}",
        "system_client": SYSTEM_CLIENT_ID,
        "analysis_id": str(analysis_id),
        "user_ids": [attacker, victim, system_tech],
        "client_ids": [client_a, client_b],
    }
    yield world

    cleanup = migrated_engine.connect()
    done = cleanup.begin()
    try:
        cleanup.execute(text("RESET ROLE"))
        cleanup.execute(text("SET LOCAL row_security = off"))
        cleanup.execute(
            text(
                """
                DELETE FROM lims_runs
                WHERE replaces_run_id IN (
                    SELECT id FROM lims_runs WHERE name LIKE :prefix
                )
                """
            ),
            {"prefix": f"%{tag}%"},
        )
        cleanup.execute(
            text("DELETE FROM lims_runs WHERE name LIKE :prefix"),
            {"prefix": f"%{tag}%"},
        )
        cleanup.execute(
            text("DELETE FROM analyses WHERE id = :id"),
            {"id": analysis_id},
        )
        cleanup.execute(
            text("DELETE FROM users WHERE id = ANY(:ids)"),
            {"ids": world["user_ids"]},
        )
        cleanup.execute(
            text("DELETE FROM clients WHERE id = ANY(:ids)"),
            {"ids": world["client_ids"]},
        )
        done.commit()
    except Exception:
        done.rollback()
        raise
    finally:
        cleanup.close()


@pytest.fixture
def lims_app_client(migrated_engine):
    """Each request runs as lims_app, the runtime role, with the production RLS hook."""

    def override_get_db():
        connection = migrated_engine.connect()
        connection.execute(text("SET ROLE lims_app"))
        connection.commit()
        maker = sessionmaker(bind=connection, join_transaction_mode="control_fully")

        @event.listens_for(maker, "after_begin")
        def _reapply_rls(session, _transaction, conn):
            user_id = session.info.get("rls_user_id")
            if user_id:
                conn.execute(
                    text("SELECT set_config('app.current_user_id', :v, true)"),
                    {"v": str(user_id)},
                )
            client_id = session.info.get("rls_client_id")
            if client_id:
                conn.execute(
                    text("SELECT set_config('app.client_id', :v, true)"),
                    {"v": str(client_id)},
                )

        session = maker()
        try:
            yield session
        finally:
            try:
                session.rollback()
            except Exception:
                pass
            try:
                session.execute(text("RESET ROLE"))
                session.commit()
            except Exception:
                try:
                    session.rollback()
                except Exception:
                    pass
            session.close()
            connection.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _commit_hidden_run(engine, world, name: str, *, owner_key: str = "victim") -> str:
    """Insert another client's run and commit it before the request under test."""
    run_id = uuid4()
    with engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        conn.execute(
            text(
                """
                INSERT INTO lims_runs (
                    id, name, status, analysis_id, created_by, modified_by
                )
                VALUES (
                    :id, :name, CAST('draft' AS lims_run_status),
                    :analysis_id, :created_by, :created_by
                )
                """
            ),
            {
                "id": run_id,
                "name": name,
                "analysis_id": world["analysis_id"],
                "created_by": world[owner_key],
            },
        )
    return str(run_id)


def _rows_named(engine, name: str):
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            conn.execute(text("RESET ROLE"))
            conn.execute(text("SET LOCAL row_security = off"))
            rows = conn.execute(
                text(
                    """
                    SELECT r.id::text AS id,
                           r.name AS name,
                           r.created_by::text AS created_by,
                           u.client_id::text AS client_id
                    FROM lims_runs r
                    JOIN users u ON u.id = r.created_by
                    WHERE r.name = :name
                    ORDER BY r.created_at
                    """
                ),
                {"name": name},
            ).mappings().all()
        finally:
            trans.rollback()
    return rows


def _mark_complete(engine, run_id: str) -> None:
    with engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        conn.execute(
            text(
                """
                UPDATE lims_runs
                SET status = CAST('complete' AS lims_run_status)
                WHERE id = :id
                """
            ),
            {"id": run_id},
        )


def _assert_both_clients(rows, name: str, first_id: str, second_client: str, second_user: str):
    assert len(rows) == 2, rows
    assert all(row["name"] == name for row in rows)
    by_id = {row["id"]: row for row in rows}
    assert first_id in by_id
    others = [row for row in rows if row["id"] != first_id]
    assert len(others) == 1
    assert others[0]["client_id"] == second_client
    assert others[0]["created_by"] == second_user


def test_hidden_run_is_not_readable_before_create(
    lims_app_client, name_world, migrated_engine
):
    """The caller who will submit the name cannot read or list the other run."""
    hidden = f"hidden-read-{name_world['tag']}"
    hidden_id = _commit_hidden_run(migrated_engine, name_world, hidden)
    headers = _headers(name_world["attacker"], name_world["attacker_username"])

    got = lims_app_client.get(f"/v1/lims-runs/{hidden_id}", headers=headers)
    assert got.status_code == 404, got.text
    assert hidden_id not in got.text

    listed = lims_app_client.get(
        "/v1/lims-runs", params={"page": 1, "size": 100}, headers=headers
    )
    assert listed.status_code == 200, listed.text
    assert hidden_id not in {row["id"] for row in listed.json()["runs"]}
    assert hidden not in listed.text


def test_create_allows_a_name_held_by_another_client(
    lims_app_client, name_world, migrated_engine
):
    """POST of a hidden name is created, and the other client's row stays."""
    hidden = f"hidden-create-{name_world['tag']}"
    hidden_id = _commit_hidden_run(migrated_engine, name_world, hidden)
    headers = _headers(name_world["attacker"], name_world["attacker_username"])

    created = lims_app_client.post(
        "/v1/lims-runs",
        json={"name": hidden, "analysis_id": name_world["analysis_id"]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == hidden
    assert body["id"] != hidden_id
    assert hidden_id not in created.text

    rows = _rows_named(migrated_engine, hidden)
    _assert_both_clients(
        rows,
        hidden,
        hidden_id,
        name_world["attacker_client"],
        str(name_world["attacker"]),
    )

    still_hidden = lims_app_client.get(f"/v1/lims-runs/{hidden_id}", headers=headers)
    assert still_hidden.status_code == 404, still_hidden.text


def test_creating_a_free_name_does_not_block_the_other_client(
    lims_app_client, name_world, migrated_engine
):
    """The first client's save must leave the same name available to the second."""
    shared = f"shared-reserve-{name_world['tag']}"
    attacker_headers = _headers(name_world["attacker"], name_world["attacker_username"])
    victim_headers = _headers(name_world["victim"], name_world["victim_username"])
    payload = {"name": shared, "analysis_id": name_world["analysis_id"]}

    first = lims_app_client.post("/v1/lims-runs", json=payload, headers=attacker_headers)
    assert first.status_code == 201, first.text
    assert first.json()["name"] == shared

    second = lims_app_client.post("/v1/lims-runs", json=payload, headers=victim_headers)
    assert second.status_code == 201, second.text
    body = second.json()
    assert body["name"] == shared
    assert body["id"] != first.json()["id"]
    assert first.json()["id"] not in second.text

    rows = _rows_named(migrated_engine, shared)
    _assert_both_clients(
        rows,
        shared,
        first.json()["id"],
        name_world["victim_client"],
        str(name_world["victim"]),
    )
    victim_cannot_read_first = lims_app_client.get(
        f"/v1/lims-runs/{first.json()['id']}", headers=victim_headers
    )
    assert victim_cannot_read_first.status_code == 404, victim_cannot_read_first.text


def test_rename_to_a_hidden_name_succeeds(
    lims_app_client, name_world, migrated_engine
):
    """PATCH name to a run the caller cannot see keeps both rows."""
    hidden = f"hidden-rename-{name_world['tag']}"
    own = f"own-rename-{name_world['tag']}"
    hidden_id = _commit_hidden_run(migrated_engine, name_world, hidden)
    headers = _headers(name_world["attacker"], name_world["attacker_username"])

    created = lims_app_client.post(
        "/v1/lims-runs",
        json={"name": own, "analysis_id": name_world["analysis_id"]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    own_id = created.json()["id"]

    renamed = lims_app_client.patch(
        f"/v1/lims-runs/{own_id}",
        json={"name": hidden},
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == hidden
    assert renamed.json()["id"] == own_id
    assert hidden_id not in renamed.text

    rows = _rows_named(migrated_engine, hidden)
    _assert_both_clients(
        rows,
        hidden,
        hidden_id,
        name_world["attacker_client"],
        str(name_world["attacker"]),
    )
    assert _rows_named(migrated_engine, own) == []


def test_same_client_duplicate_create_is_rejected(
    lims_app_client, name_world, migrated_engine
):
    """A name this caller can already see is not created a second time."""
    visible = f"visible-create-{name_world['tag']}"
    headers = _headers(name_world["attacker"], name_world["attacker_username"])
    payload = {"name": visible, "analysis_id": name_world["analysis_id"]}

    first = lims_app_client.post("/v1/lims-runs", json=payload, headers=headers)
    assert first.status_code == 201, first.text

    second = lims_app_client.post("/v1/lims-runs", json=payload, headers=headers)
    assert second.status_code in (400, 409), second.text

    rows = _rows_named(migrated_engine, visible)
    assert len(rows) == 1
    assert rows[0]["id"] == first.json()["id"]


def test_same_client_rename_is_rejected(
    lims_app_client, name_world, migrated_engine
):
    """Renaming onto a run this caller can see leaves both names unchanged."""
    first_name = f"visible-a-{name_world['tag']}"
    second_name = f"visible-b-{name_world['tag']}"
    headers = _headers(name_world["attacker"], name_world["attacker_username"])

    first = lims_app_client.post(
        "/v1/lims-runs",
        json={"name": first_name, "analysis_id": name_world["analysis_id"]},
        headers=headers,
    )
    second = lims_app_client.post(
        "/v1/lims-runs",
        json={"name": second_name, "analysis_id": name_world["analysis_id"]},
        headers=headers,
    )
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    renamed = lims_app_client.patch(
        f"/v1/lims-runs/{second.json()['id']}",
        json={"name": first_name},
        headers=headers,
    )
    assert renamed.status_code in (400, 409), renamed.text

    assert len(_rows_named(migrated_engine, first_name)) == 1
    second_rows = _rows_named(migrated_engine, second_name)
    assert len(second_rows) == 1
    assert second_rows[0]["id"] == second.json()["id"]


def test_rerun_can_use_a_name_held_by_another_client(
    lims_app_client, name_world, migrated_engine
):
    """An explicit rerun name that only another client holds is stored as given."""
    hidden = f"hidden-rerun-{name_world['tag']}"
    own = f"own-rerun-{name_world['tag']}"
    hidden_id = _commit_hidden_run(migrated_engine, name_world, hidden)
    headers = _headers(name_world["attacker"], name_world["attacker_username"])

    created = lims_app_client.post(
        "/v1/lims-runs",
        json={"name": own, "analysis_id": name_world["analysis_id"]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    _mark_complete(migrated_engine, created.json()["id"])

    rerun = lims_app_client.post(
        f"/v1/lims-runs/{created.json()['id']}/rerun",
        json={"name": hidden},
        headers=headers,
    )
    assert rerun.status_code == 201, rerun.text
    body = rerun.json()
    assert body["name"] == hidden
    assert body["id"] != hidden_id
    assert body["id"] != created.json()["id"]
    assert hidden_id not in rerun.text

    rows = _rows_named(migrated_engine, hidden)
    _assert_both_clients(
        rows,
        hidden,
        hidden_id,
        name_world["attacker_client"],
        str(name_world["attacker"]),
    )


def test_system_client_technician_can_reuse_a_hidden_name(
    lims_app_client, name_world, migrated_engine
):
    """A non-admin on the system client gets the same per-client name."""
    hidden = f"hidden-system-{name_world['tag']}"
    hidden_id = _commit_hidden_run(migrated_engine, name_world, hidden)
    headers = _headers(name_world["system_tech"], name_world["system_username"])

    got = lims_app_client.get(f"/v1/lims-runs/{hidden_id}", headers=headers)
    assert got.status_code == 404, got.text

    created = lims_app_client.post(
        "/v1/lims-runs",
        json={"name": hidden, "analysis_id": name_world["analysis_id"]},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    assert created.json()["name"] == hidden
    assert hidden_id not in created.text

    rows = _rows_named(migrated_engine, hidden)
    _assert_both_clients(
        rows,
        hidden,
        hidden_id,
        name_world["system_client"],
        str(name_world["system_tech"]),
    )
