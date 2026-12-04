"""Cross-tenant run-name isolation.

A lab technician in one client must be able to create, rename, and rerun a
LIMS run using a name that another client already holds. Row-level security
hides that other run, and the repository documents that two clients may reuse
a run name. These tests state that safe behavior.

They fail while ``lims_runs.name`` is unique for the whole database. The
hidden row is committed before the request. Looking the name up again under
the same row-level security policy still does not see it, so the insert still
hits the global unique constraint and these tests still fail.

A name the caller can already see stays a conflict, and that refusal must not
add a second row.

Lab Manager reaches the same three service methods through the same
``experiment:manage`` dependency. There is no separate name path for that
role. Administrator is not an attacker here: ``is_admin()`` can read every
run, so the visible-name conflict is the intended response.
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
TECH_ROLE = "Lab Technician"


def _headers(user_id, username: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": TECH_ROLE,
            "permissions": ["experiment:manage"],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _super(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        return conn.execute(text(sql), params or {}).scalar()


def _rows(engine, sql, params=None):
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        return conn.execute(text(sql), params or {}).mappings().all()


def _run_count(engine, name: str) -> int:
    return int(
        _super(
            engine,
            "SELECT count(*) FROM lims_runs WHERE name = :n",
            {"n": name},
        )
        or 0
    )


def _insert_run(engine, *, run_id, name, user_id, analysis_id, status="draft"):
    with engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(
            text(
                """
                INSERT INTO lims_runs (
                    id, name, status, analysis_id, created_by, modified_by
                )
                VALUES (
                    CAST(:id AS uuid), :name, :status, CAST(:analysis AS uuid),
                    CAST(:user AS uuid), CAST(:user AS uuid)
                )
                """
            ),
            {
                "id": str(run_id),
                "name": name,
                "status": status,
                "analysis": str(analysis_id),
                "user": str(user_id),
            },
        )


@pytest.fixture
def run_name_world(migrated_engine):
    """Two clients, three lab technicians, one analysis, one hidden run."""
    tag = uuid4().hex[:10]
    ids = {
        "attacker_client": str(uuid4()),
        "victim_client": str(uuid4()),
        "attacker": str(uuid4()),
        "colleague": str(uuid4()),
        "victim": str(uuid4()),
        "analysis": str(uuid4()),
        "hidden_run": str(uuid4()),
        "hidden_name": f"hidden-run-{tag}",
        "attacker_username": f"rn_atk_{tag}",
        "colleague_username": f"rn_col_{tag}",
        "victim_username": f"rn_vic_{tag}",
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
                "UPDATE lab_settings SET timezone = 'UTC' "
                "WHERE id = CAST(:id AS uuid)"
            ),
            {"id": LAB_SETTINGS_ID},
        )
        role_id = conn.execute(
            text("SELECT id::text FROM roles WHERE name = :n"),
            {"n": TECH_ROLE},
        ).scalar()
        assert role_id
        ids["role"] = role_id
        for key, name in (
            ("attacker_client", f"Run Name Attacker {tag}"),
            ("victim_client", f"Run Name Victim {tag}"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO clients (id, name, description, active, billing_info)
                    VALUES (CAST(:id AS uuid), :name, '', true, '{}'::jsonb)
                    """
                ),
                {"id": ids[key], "name": name},
            )
        for key, username, client_key in (
            ("attacker", ids["attacker_username"], "attacker_client"),
            ("colleague", ids["colleague_username"], "attacker_client"),
            ("victim", ids["victim_username"], "victim_client"),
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
        conn.execute(
            text(
                """
                INSERT INTO analyses (id, name, active, created_by, modified_by)
                VALUES (
                    CAST(:id AS uuid), :name, true,
                    CAST(:user AS uuid), CAST(:user AS uuid)
                )
                """
            ),
            {
                "id": ids["analysis"],
                "name": f"Run Name Analysis {tag}",
                "user": ids["attacker"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO lims_runs (
                    id, name, status, analysis_id, created_by, modified_by
                )
                VALUES (
                    CAST(:id AS uuid), :name, 'draft', CAST(:analysis AS uuid),
                    CAST(:user AS uuid), CAST(:user AS uuid)
                )
                """
            ),
            {
                "id": ids["hidden_run"],
                "name": ids["hidden_name"],
                "analysis": ids["analysis"],
                "user": ids["victim"],
            },
        )
    remember_lab_zone("UTC")
    yield ids
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        scope = {
            "u1": ids["attacker"],
            "u2": ids["colleague"],
            "u3": ids["victim"],
            "a": ids["analysis"],
            "c1": ids["attacker_client"],
            "c2": ids["victim_client"],
        }
        users = "CAST(:u1 AS uuid), CAST(:u2 AS uuid), CAST(:u3 AS uuid)"
        conn.execute(
            text(
                f"""
                DELETE FROM lims_runs
                WHERE replaces_run_id IN (
                    SELECT id FROM lims_runs WHERE created_by IN ({users})
                )
                """
            ),
            scope,
        )
        conn.execute(
            text(f"DELETE FROM lims_runs WHERE created_by IN ({users})"),
            scope,
        )
        conn.execute(
            text("DELETE FROM analyses WHERE id = CAST(:a AS uuid)"),
            scope,
        )
        conn.execute(
            text(f"DELETE FROM users WHERE id IN ({users})"),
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


def _victim_headers(world):
    return _headers(world["victim"], world["victim_username"])


def _colleague_headers(world):
    return _headers(world["colleague"], world["colleague_username"])


def _create(client, headers, world, name):
    return client.post(
        "/v1/lims-runs",
        json={"name": name, "analysis_id": world["analysis"]},
        headers=headers,
    )


def _listed_ids(client, headers) -> list:
    response = client.get("/v1/lims-runs?size=100", headers=headers)
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["runs"]]


def _assert_other_run_stays_hidden(client, headers, world, migrated_engine):
    """The other client's run is not readable, and it is still stored."""
    listed = _listed_ids(client, headers)
    assert world["hidden_run"] not in listed
    hidden = client.get(f"/v1/lims-runs/{world['hidden_run']}", headers=headers)
    assert hidden.status_code == 404, hidden.text
    assert world["hidden_run"] not in hidden.text
    stored = _rows(
        migrated_engine,
        """
        SELECT id::text AS id, name, created_by::text AS created_by
        FROM lims_runs WHERE id = CAST(:id AS uuid)
        """,
        {"id": world["hidden_run"]},
    )
    assert len(stored) == 1
    assert stored[0]["name"] == world["hidden_name"]
    assert stored[0]["created_by"] == world["victim"]


def test_hidden_run_name_can_be_created_by_the_other_client(
    lims_app_client, run_name_world, migrated_engine
):
    """Another client's run title is reusable, and the hidden row stays hidden."""
    headers = _attacker_headers(run_name_world)
    _assert_other_run_stays_hidden(
        lims_app_client, headers, run_name_world, migrated_engine
    )
    created = _create(
        lims_app_client, headers, run_name_world, run_name_world["hidden_name"]
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == run_name_world["hidden_name"]
    assert body["id"] != run_name_world["hidden_run"]
    assert run_name_world["hidden_run"] not in created.text
    assert _run_count(migrated_engine, run_name_world["hidden_name"]) == 2
    owners = {
        row["created_by"]
        for row in _rows(
            migrated_engine,
            """
            SELECT created_by::text AS created_by
            FROM lims_runs WHERE name = :n
            """,
            {"n": run_name_world["hidden_name"]},
        )
    }
    assert owners == {run_name_world["attacker"], run_name_world["victim"]}
    listed = _listed_ids(lims_app_client, headers)
    assert body["id"] in listed
    assert run_name_world["hidden_run"] not in listed
    _assert_other_run_stays_hidden(
        lims_app_client, headers, run_name_world, migrated_engine
    )


def test_taking_a_free_name_does_not_block_the_other_client(
    lims_app_client, run_name_world, migrated_engine
):
    """A name this client saves is still available to the other client."""
    name = f"shared-run-{run_name_world['tag']}"
    first = _create(
        lims_app_client, _attacker_headers(run_name_world), run_name_world, name
    )
    assert first.status_code == 201, first.text
    second = _create(
        lims_app_client, _victim_headers(run_name_world), run_name_world, name
    )
    assert second.status_code == 201, second.text
    assert first.json()["id"] != second.json()["id"]
    assert _run_count(migrated_engine, name) == 2
    attacker_ids = _listed_ids(lims_app_client, _attacker_headers(run_name_world))
    victim_ids = _listed_ids(lims_app_client, _victim_headers(run_name_world))
    assert first.json()["id"] in attacker_ids
    assert second.json()["id"] not in attacker_ids
    assert second.json()["id"] in victim_ids
    assert first.json()["id"] not in victim_ids


def test_rename_to_a_hidden_run_name_keeps_both_rows(
    lims_app_client, run_name_world, migrated_engine
):
    headers = _attacker_headers(run_name_world)
    original = f"rename-from-{run_name_world['tag']}"
    created = _create(lims_app_client, headers, run_name_world, original)
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    renamed = lims_app_client.patch(
        f"/v1/lims-runs/{run_id}",
        json={"name": run_name_world["hidden_name"]},
        headers=headers,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["id"] == run_id
    assert renamed.json()["name"] == run_name_world["hidden_name"]
    assert run_name_world["hidden_run"] not in renamed.text
    assert _run_count(migrated_engine, original) == 0
    assert _run_count(migrated_engine, run_name_world["hidden_name"]) == 2
    _assert_other_run_stays_hidden(
        lims_app_client, headers, run_name_world, migrated_engine
    )


def test_rerun_explicit_name_may_match_a_hidden_run(
    lims_app_client, run_name_world, migrated_engine
):
    source_id = uuid4()
    source_name = f"source-explicit-{run_name_world['tag']}"
    _insert_run(
        migrated_engine,
        run_id=source_id,
        name=source_name,
        user_id=run_name_world["attacker"],
        analysis_id=run_name_world["analysis"],
        status="running",
    )
    response = lims_app_client.post(
        f"/v1/lims-runs/{source_id}/rerun",
        json={"name": run_name_world["hidden_name"]},
        headers=_attacker_headers(run_name_world),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == run_name_world["hidden_name"]
    assert body["id"] != run_name_world["hidden_run"]
    assert body["replaces_run_id"] == str(source_id)
    assert _run_count(migrated_engine, run_name_world["hidden_name"]) == 2
    _assert_other_run_stays_hidden(
        lims_app_client,
        _attacker_headers(run_name_world),
        run_name_world,
        migrated_engine,
    )


def test_rerun_generated_name_may_match_a_hidden_run(
    lims_app_client, run_name_world, migrated_engine
):
    """The suffix search must not treat a hidden 'name rerun' as taken."""
    source_id = uuid4()
    source_name = f"source-auto-{run_name_world['tag']}"
    taken = f"{source_name} rerun"
    hidden_id = uuid4()
    _insert_run(
        migrated_engine,
        run_id=hidden_id,
        name=taken,
        user_id=run_name_world["victim"],
        analysis_id=run_name_world["analysis"],
        status="draft",
    )
    _insert_run(
        migrated_engine,
        run_id=source_id,
        name=source_name,
        user_id=run_name_world["attacker"],
        analysis_id=run_name_world["analysis"],
        status="running",
    )
    response = lims_app_client.post(
        f"/v1/lims-runs/{source_id}/rerun",
        headers=_attacker_headers(run_name_world),
    )
    assert response.status_code == 201, response.text
    assert response.json()["name"] == taken
    assert response.json()["id"] != str(hidden_id)
    assert _run_count(migrated_engine, taken) == 2
    hidden = lims_app_client.get(
        f"/v1/lims-runs/{hidden_id}",
        headers=_attacker_headers(run_name_world),
    )
    assert hidden.status_code == 404, hidden.text


def test_same_client_duplicate_create_is_rejected_without_a_second_row(
    lims_app_client, run_name_world, migrated_engine
):
    name = f"same-client-{run_name_world['tag']}"
    first = _create(
        lims_app_client, _attacker_headers(run_name_world), run_name_world, name
    )
    assert first.status_code == 201, first.text
    before = _run_count(migrated_engine, name)
    again = _create(
        lims_app_client, _colleague_headers(run_name_world), run_name_world, name
    )
    assert again.status_code == 400, again.text
    assert name in again.text
    assert "already exists" in again.text
    assert _run_count(migrated_engine, name) == before == 1


def test_same_client_rename_is_rejected_without_changing_the_row(
    lims_app_client, run_name_world, migrated_engine
):
    taken = f"taken-visible-{run_name_world['tag']}"
    other = f"other-visible-{run_name_world['tag']}"
    headers = _attacker_headers(run_name_world)
    first = _create(lims_app_client, headers, run_name_world, taken)
    second = _create(lims_app_client, headers, run_name_world, other)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    response = lims_app_client.patch(
        f"/v1/lims-runs/{second.json()['id']}",
        json={"name": taken},
        headers=headers,
    )
    assert response.status_code == 400, response.text
    assert taken in response.text
    assert _run_count(migrated_engine, taken) == 1
    assert _run_count(migrated_engine, other) == 1
    kept = _super(
        migrated_engine,
        "SELECT name FROM lims_runs WHERE id = CAST(:id AS uuid)",
        {"id": second.json()["id"]},
    )
    assert kept == other


def test_same_client_rerun_suffix_skips_a_visible_name(
    lims_app_client, run_name_world, migrated_engine
):
    source_id = uuid4()
    source_name = f"source-suffix-{run_name_world['tag']}"
    visible = f"{source_name} rerun"
    _insert_run(
        migrated_engine,
        run_id=uuid4(),
        name=visible,
        user_id=run_name_world["colleague"],
        analysis_id=run_name_world["analysis"],
        status="draft",
    )
    _insert_run(
        migrated_engine,
        run_id=source_id,
        name=source_name,
        user_id=run_name_world["attacker"],
        analysis_id=run_name_world["analysis"],
        status="running",
    )
    response = lims_app_client.post(
        f"/v1/lims-runs/{source_id}/rerun",
        headers=_attacker_headers(run_name_world),
    )
    assert response.status_code == 201, response.text
    assert response.json()["name"] == f"{visible} 2"
    assert _run_count(migrated_engine, visible) == 1
    assert _run_count(migrated_engine, f"{visible} 2") == 1
