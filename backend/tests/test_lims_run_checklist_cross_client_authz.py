"""Cross-client authorization for lims run checklists.

A lab technician in one client organization who already holds experiment:manage
must not read or change a checklist on a run created by another client.
The parent run stays hidden. These tests fail until both the checklist row
policy and the checklist service enforce that same boundary.

Run from backend/:

    pytest tests/test_lims_run_checklist_cross_client_authz.py -q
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


VICTIM_NOTE = "victim-step-note"
OWN_NOTE = "own-step-note"
STOLEN_NOTE = "written-by-other-client"


def _headers(user_id, username: str, role: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": role,
            "permissions": ["experiment:manage"],
            "pwd_epoch": 0,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _grant_lims_app(conn) -> None:
    """Match ensure_lims_app_role after migrations: lims_app can use the tables."""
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


def _insert_run(conn, *, template_id, created_by, name: str):
    run_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO lims_runs (
                id, name, status, experiment_template_id, created_by, modified_by
            )
            VALUES (
                :id, :name, CAST('draft' AS lims_run_status), :template_id, :created_by, :created_by
            )
            """
        ),
        {
            "id": run_id,
            "name": name,
            "template_id": template_id,
            "created_by": created_by,
        },
    )
    return run_id


def _insert_checklist(conn, *, run_id, created_by, name: str, description: str):
    checklist_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO lims_run_checklists (
                id, lims_run_id, name, description, sort_order, created_by, modified_by
            )
            VALUES (:id, :run_id, :name, :description, 0, :created_by, :created_by)
            """
        ),
        {
            "id": checklist_id,
            "run_id": run_id,
            "name": name,
            "description": description,
            "created_by": created_by,
        },
    )
    return checklist_id


def _insert_step(
    conn,
    *,
    checklist_id,
    created_by,
    name: str,
    status: str,
    notes: str,
    sort_order: int,
):
    step_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO lims_run_checklist_steps (
                id, checklist_id, name, description, sort_order, status, notes,
                created_by, modified_by
            )
            VALUES (
                :id, :checklist_id, :name, :description, :sort_order,
                CAST(:status AS lims_run_checklist_step_status), :notes,
                :created_by, :created_by
            )
            """
        ),
        {
            "id": step_id,
            "checklist_id": checklist_id,
            "name": name,
            "description": notes,
            "sort_order": sort_order,
            "status": status,
            "notes": notes,
            "created_by": created_by,
        },
    )
    return step_id


@pytest.fixture(scope="module")
def checklist_world(migrated_engine):
    """Two client orgs. Org A lab tech, lab manager, and admin. Org B owns the run."""
    suffix = uuid4().hex[:8]
    victim_name = f"VictimChecklist{suffix}"
    victim_description = f"VictimDescription{suffix}"
    victim_note = f"{VICTIM_NOTE}-{suffix}"
    own_name = f"OwnChecklist{suffix}"
    own_description = f"OwnDescription{suffix}"
    own_note = f"{OWN_NOTE}-{suffix}"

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
        manager_role = _role_id(conn, "Lab Manager")
        admin_role = _role_id(conn, "Administrator")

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
                "a_name": f"ChecklistClientA{suffix}",
                "b_name": f"ChecklistClientB{suffix}",
            },
        )
        attacker = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_a,
            username=f"tech-a-{suffix}",
            email=f"tech-a-{suffix}@example.com",
            display=f"TechA{suffix}",
        )
        manager = _insert_user(
            conn,
            role_id=manager_role,
            client_id=client_a,
            username=f"manager-a-{suffix}",
            email=f"manager-a-{suffix}@example.com",
            display=f"ManagerA{suffix}",
        )
        admin = _insert_user(
            conn,
            role_id=admin_role,
            client_id=client_a,
            username=f"admin-a-{suffix}",
            email=f"admin-a-{suffix}@example.com",
            display=f"AdminA{suffix}",
        )
        owner = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_b,
            username=f"tech-b-{suffix}",
            email=f"tech-b-{suffix}@example.com",
            display=f"TechB{suffix}",
        )
        template_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO experiment_templates (
                    id, name, template_definition, created_by, modified_by
                )
                VALUES (:id, :name, '{}'::jsonb, :created_by, :created_by)
                """
            ),
            {
                "id": template_id,
                "name": f"ChecklistTemplate{suffix}",
                "created_by": owner,
            },
        )
        own_template_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO experiment_templates (
                    id, name, template_definition, created_by, modified_by
                )
                VALUES (:id, :name, '{}'::jsonb, :created_by, :created_by)
                """
            ),
            {
                "id": own_template_id,
                "name": f"OwnChecklistTemplate{suffix}",
                "created_by": attacker,
            },
        )
        victim_run = _insert_run(
            conn,
            template_id=template_id,
            created_by=owner,
            name=f"VictimRun{suffix}",
        )
        own_run = _insert_run(
            conn,
            template_id=own_template_id,
            created_by=attacker,
            name=f"OwnRun{suffix}",
        )
        victim_checklist = _insert_checklist(
            conn,
            run_id=victim_run,
            created_by=owner,
            name=victim_name,
            description=victim_description,
        )
        victim_delete = _insert_checklist(
            conn,
            run_id=victim_run,
            created_by=owner,
            name=f"VictimDelete{suffix}",
            description=f"VictimDeleteDescription{suffix}",
        )
        victim_add = _insert_checklist(
            conn,
            run_id=victim_run,
            created_by=owner,
            name=f"VictimAdd{suffix}",
            description=f"VictimAddDescription{suffix}",
        )
        own_checklist = _insert_checklist(
            conn,
            run_id=own_run,
            created_by=attacker,
            name=own_name,
            description=own_description,
        )
        own_delete = _insert_checklist(
            conn,
            run_id=own_run,
            created_by=attacker,
            name=f"OwnDelete{suffix}",
            description=f"OwnDeleteDescription{suffix}",
        )
        own_add = _insert_checklist(
            conn,
            run_id=own_run,
            created_by=attacker,
            name=f"OwnAdd{suffix}",
            description=f"OwnAddDescription{suffix}",
        )
        steps = {
            "victim_read": _insert_step(
                conn,
                checklist_id=victim_checklist,
                created_by=owner,
                name=f"VictimReadStep{suffix}",
                status="queued",
                notes=victim_note,
                sort_order=0,
            ),
            "victim_notes": _insert_step(
                conn,
                checklist_id=victim_checklist,
                created_by=owner,
                name=f"VictimNotesStep{suffix}",
                status="queued",
                notes=victim_note,
                sort_order=1,
            ),
            "victim_start": _insert_step(
                conn,
                checklist_id=victim_checklist,
                created_by=owner,
                name=f"VictimStartStep{suffix}",
                status="queued",
                notes=victim_note,
                sort_order=2,
            ),
            "victim_complete": _insert_step(
                conn,
                checklist_id=victim_checklist,
                created_by=owner,
                name=f"VictimCompleteStep{suffix}",
                status="in_process",
                notes=victim_note,
                sort_order=3,
            ),
            "victim_fail": _insert_step(
                conn,
                checklist_id=victim_checklist,
                created_by=owner,
                name=f"VictimFailStep{suffix}",
                status="queued",
                notes=victim_note,
                sort_order=4,
            ),
            "own_notes": _insert_step(
                conn,
                checklist_id=own_checklist,
                created_by=attacker,
                name=f"OwnNotesStep{suffix}",
                status="queued",
                notes=own_note,
                sort_order=0,
            ),
            "own_start": _insert_step(
                conn,
                checklist_id=own_checklist,
                created_by=attacker,
                name=f"OwnStartStep{suffix}",
                status="queued",
                notes=own_note,
                sort_order=1,
            ),
            "own_complete": _insert_step(
                conn,
                checklist_id=own_checklist,
                created_by=attacker,
                name=f"OwnCompleteStep{suffix}",
                status="in_process",
                notes=own_note,
                sort_order=2,
            ),
            "own_fail": _insert_step(
                conn,
                checklist_id=own_checklist,
                created_by=attacker,
                name=f"OwnFailStep{suffix}",
                status="queued",
                notes=own_note,
                sort_order=3,
            ),
        }
        trans.commit()
    except Exception:
        trans.rollback()
        conn.close()
        raise

    world = {
        "suffix": suffix,
        "attacker": attacker,
        "manager": manager,
        "admin": admin,
        "owner": owner,
        "attacker_username": f"tech-a-{suffix}",
        "manager_username": f"manager-a-{suffix}",
        "admin_username": f"admin-a-{suffix}",
        "victim_run": victim_run,
        "own_run": own_run,
        "victim_checklist": victim_checklist,
        "victim_delete": victim_delete,
        "victim_add": victim_add,
        "own_checklist": own_checklist,
        "own_delete": own_delete,
        "own_add": own_add,
        "victim_name": victim_name,
        "victim_description": victim_description,
        "victim_note": victim_note,
        "own_name": own_name,
        "own_description": own_description,
        "own_note": own_note,
        "delete_name": f"VictimDelete{suffix}",
        "add_name": f"VictimAdd{suffix}",
        "steps": steps,
        "client_ids": [client_a, client_b],
        "user_ids": [attacker, manager, admin, owner],
        "template_ids": [template_id, own_template_id],
    }
    try:
        yield world
    finally:
        cleanup = migrated_engine.connect()
        done = cleanup.begin()
        try:
            cleanup.execute(text("RESET ROLE"))
            cleanup.execute(text("SET LOCAL row_security = off"))
            cleanup.execute(
                text("DELETE FROM lims_run_checklist_steps WHERE checklist_id = ANY(:ids)"),
                {
                    "ids": [
                        victim_checklist,
                        victim_delete,
                        victim_add,
                        own_checklist,
                        own_delete,
                        own_add,
                    ]
                },
            )
            cleanup.execute(
                text("DELETE FROM lims_run_checklists WHERE lims_run_id = ANY(:ids)"),
                {"ids": [victim_run, own_run]},
            )
            cleanup.execute(
                text("DELETE FROM lims_runs WHERE id = ANY(:ids)"),
                {"ids": [victim_run, own_run]},
            )
            cleanup.execute(
                text("DELETE FROM experiment_templates WHERE id = ANY(:ids)"),
                {"ids": [template_id, own_template_id]},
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
        conn.close()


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


def _attacker_headers(world) -> dict:
    return _headers(world["attacker"], world["attacker_username"], "Lab Technician")


def _as_lims_app(conn, user_id) -> None:
    conn.execute(text("SET ROLE lims_app"))
    who = conn.execute(
        text(
            """
            SELECT current_user,
                   rolsuper,
                   rolbypassrls
            FROM pg_roles
            WHERE rolname = current_user
            """
        )
    ).one()
    assert who[0] == "lims_app"
    assert who[1] is False
    assert who[2] is False
    conn.execute(
        text("SELECT set_config('app.current_user_id', :user_id, true)"),
        {"user_id": str(user_id)},
    )


def _reset_reader(conn) -> None:
    conn.execute(text("RESET ROLE"))
    conn.execute(text("SET LOCAL row_security = off"))


def _step_row(engine, step_id):
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _reset_reader(conn)
            row = conn.execute(
                text(
                    """
                    SELECT notes, status::text
                    FROM lims_run_checklist_steps
                    WHERE id = :id
                    """
                ),
                {"id": step_id},
            ).one()
        finally:
            trans.rollback()
    return row[0], row[1]


def _checklist_row(engine, checklist_id):
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _reset_reader(conn)
            row = conn.execute(
                text(
                    """
                    SELECT name, description
                    FROM lims_run_checklists
                    WHERE id = :id
                    """
                ),
                {"id": checklist_id},
            ).one_or_none()
        finally:
            trans.rollback()
    return row


def _step_count(engine, checklist_id) -> int:
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _reset_reader(conn)
            count = conn.execute(
                text(
                    """
                    SELECT count(*)
                    FROM lims_run_checklist_steps
                    WHERE checklist_id = :id
                    """
                ),
                {"id": checklist_id},
            ).scalar()
        finally:
            trans.rollback()
    return int(count)


def _assert_hidden(response, *needles: str) -> None:
    assert response.status_code == 404, response.text
    for needle in needles:
        assert needle not in response.text


def test_policy_hides_other_client_checklist_when_own_checklist_is_visible(
    migrated_engine, checklist_world
):
    """Role-only experiment access must not open the other client's rows.

    The caller's own checklist is visible in the same transaction, then the
    victim id is read, updated, and deleted. A check that only proves the
    caller has some checklist must not let those statements touch the victim.
    """
    world = checklist_world
    with migrated_engine.connect() as conn:
        trans = conn.begin()
        try:
            _as_lims_app(conn, world["attacker"])
            own = conn.execute(
                text("SELECT name, description FROM lims_run_checklists WHERE id = :id"),
                {"id": world["own_checklist"]},
            ).one_or_none()
            assert own is not None, "caller cannot see their own checklist"
            assert own[0] == world["own_name"]

            hidden_run = conn.execute(
                text("SELECT id FROM lims_runs WHERE id = :id"),
                {"id": world["victim_run"]},
            ).fetchall()
            assert hidden_run == []

            hidden = conn.execute(
                text("SELECT name, description FROM lims_run_checklists WHERE id = :id"),
                {"id": world["victim_checklist"]},
            ).fetchall()
            assert hidden == []

            hidden_step = conn.execute(
                text("SELECT notes, status::text FROM lims_run_checklist_steps WHERE id = :id"),
                {"id": world["steps"]["victim_notes"]},
            ).fetchall()
            assert hidden_step == []
        finally:
            trans.rollback()
            conn.execute(text("RESET ROLE"))


def _policy_mutation(migrated_engine, user_id, statement: str, params: dict):
    """Run one write as lims_app after proving the caller's own checklist is visible."""
    with migrated_engine.connect() as conn:
        trans = conn.begin()
        try:
            _as_lims_app(conn, user_id)
            own_checklist = params.pop("own_checklist")
            own = conn.execute(
                text("SELECT id FROM lims_run_checklists WHERE id = :id"),
                {"id": own_checklist},
            ).one_or_none()
            assert own is not None
            try:
                touched = conn.execute(text(statement), params).fetchall()
            except Exception as exc:
                if "row-level security" not in str(exc).lower():
                    raise
                touched = []
            assert touched == []
        finally:
            trans.rollback()
            conn.execute(text("RESET ROLE"))


def test_policy_update_notes_does_not_touch_other_client(migrated_engine, checklist_world):
    world = checklist_world
    _policy_mutation(
        migrated_engine,
        world["attacker"],
        """
        UPDATE lims_run_checklist_steps
        SET notes = :notes
        WHERE id = :id
        RETURNING id
        """,
        {
            "own_checklist": world["own_checklist"],
            "id": world["steps"]["victim_notes"],
            "notes": STOLEN_NOTE,
        },
    )


def test_policy_update_status_does_not_touch_other_client(migrated_engine, checklist_world):
    world = checklist_world
    _policy_mutation(
        migrated_engine,
        world["attacker"],
        """
        UPDATE lims_run_checklist_steps
        SET status = CAST('failed' AS lims_run_checklist_step_status)
        WHERE id = :id
        RETURNING id
        """,
        {
            "own_checklist": world["own_checklist"],
            "id": world["steps"]["victim_fail"],
        },
    )


def test_policy_delete_does_not_touch_other_client(migrated_engine, checklist_world):
    world = checklist_world
    _policy_mutation(
        migrated_engine,
        world["attacker"],
        "DELETE FROM lims_run_checklists WHERE id = :id RETURNING id",
        {"own_checklist": world["own_checklist"], "id": world["victim_delete"]},
    )


def test_policy_insert_step_does_not_land_on_other_client(migrated_engine, checklist_world):
    world = checklist_world
    _policy_mutation(
        migrated_engine,
        world["attacker"],
        """
        INSERT INTO lims_run_checklist_steps (
            id, checklist_id, name, sort_order, status, notes, created_by, modified_by
        )
        VALUES (
            :new_id, :checklist_id, 'inserted-by-other-client', 9,
            CAST('queued' AS lims_run_checklist_step_status), :notes, :created_by, :created_by
        )
        RETURNING id
        """,
        {
            "own_checklist": world["own_checklist"],
            "new_id": uuid4(),
            "checklist_id": world["victim_add"],
            "notes": STOLEN_NOTE,
            "created_by": world["attacker"],
        },
    )


def test_hidden_run_checklist_is_not_readable(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    run = lims_app_client.get(f"/v1/lims-runs/{world['victim_run']}", headers=headers)
    assert run.status_code == 404, run.text
    assert world["victim_name"] not in run.text

    listed = lims_app_client.get(
        f"/v1/lims-runs/{world['victim_run']}/checklists",
        headers=headers,
    )
    _assert_hidden(listed, world["victim_name"], world["victim_description"], world["victim_note"])

    created = lims_app_client.post(
        f"/v1/lims-runs/{world['victim_run']}/checklists",
        headers=headers,
        json={"name": f"should-not-create-{world['suffix']}", "description": STOLEN_NOTE},
    )
    _assert_hidden(created, world["victim_name"], world["victim_note"])
    with migrated_engine.connect() as conn:
        trans = conn.begin()
        try:
            _reset_reader(conn)
            planted = conn.execute(
                text("SELECT id FROM lims_run_checklists WHERE name = :name"),
                {"name": f"should-not-create-{world['suffix']}"},
            ).fetchall()
        finally:
            trans.rollback()
    assert planted == []

    own = lims_app_client.get(
        f"/v1/lims-run-checklists/{world['own_checklist']}",
        headers=headers,
    )
    assert own.status_code == 200, own.text
    assert own.json()["name"] == world["own_name"]

    got = lims_app_client.get(
        f"/v1/lims-run-checklists/{world['victim_checklist']}",
        headers=headers,
    )
    _assert_hidden(got, world["victim_name"], world["victim_description"], world["victim_note"])


def test_cross_client_cannot_list_or_get_steps(lims_app_client, checklist_world):
    world = checklist_world
    headers = _attacker_headers(world)
    own_steps = lims_app_client.get(
        f"/v1/lims-run-checklists/{world['own_checklist']}/steps",
        headers=headers,
    )
    assert own_steps.status_code == 200, own_steps.text
    assert world["own_note"] in own_steps.text

    steps = lims_app_client.get(
        f"/v1/lims-run-checklists/{world['victim_checklist']}/steps",
        headers=headers,
    )
    _assert_hidden(steps, world["victim_name"], world["victim_note"])


def test_cross_client_cannot_get_step(lims_app_client, checklist_world):
    world = checklist_world
    headers = _attacker_headers(world)
    own_step = lims_app_client.get(
        f"/v1/lims-run-checklist-steps/{world['steps']['own_notes']}",
        headers=headers,
    )
    assert own_step.status_code == 200, own_step.text
    assert own_step.json()["id"] == str(world["steps"]["own_notes"])

    step = lims_app_client.get(
        f"/v1/lims-run-checklist-steps/{world['steps']['victim_read']}",
        headers=headers,
    )
    _assert_hidden(step, world["victim_note"], world["victim_name"])


def test_lab_manager_cannot_read_other_client_checklist(lims_app_client, checklist_world):
    world = checklist_world
    headers = _headers(world["manager"], world["manager_username"], "Lab Manager")
    got = lims_app_client.get(
        f"/v1/lims-run-checklists/{world['victim_checklist']}",
        headers=headers,
    )
    _assert_hidden(got, world["victim_name"], world["victim_description"], world["victim_note"])


def test_administrator_can_read_other_client_checklist(lims_app_client, checklist_world):
    """Administrators keep the same cross-client visibility they have on runs."""
    world = checklist_world
    headers = _headers(world["admin"], world["admin_username"], "Administrator")
    got = lims_app_client.get(
        f"/v1/lims-run-checklists/{world['victim_checklist']}",
        headers=headers,
    )
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["name"] == world["victim_name"]
    assert body["description"] == world["victim_description"]
    assert world["victim_note"] in got.text


def test_cross_client_notes_update_does_not_land(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    own_step = world["steps"]["own_notes"]
    victim_step = world["steps"]["victim_notes"]
    own_updated = f"own-updated-{world['suffix']}"

    own = lims_app_client.patch(
        f"/v1/lims-run-checklist-steps/{own_step}/notes",
        headers=headers,
        json={"notes": own_updated},
    )
    assert own.status_code == 200, own.text
    assert own.json()["id"] == str(own_step)
    assert _step_row(migrated_engine, own_step)[0] == own_updated

    stolen = lims_app_client.patch(
        f"/v1/lims-run-checklist-steps/{victim_step}/notes",
        headers=headers,
        json={"notes": STOLEN_NOTE},
    )
    _assert_hidden(stolen, world["victim_note"], world["victim_name"], STOLEN_NOTE)
    assert _step_row(migrated_engine, victim_step) == (world["victim_note"], "queued")
    assert _step_row(migrated_engine, own_step)[0] == own_updated


def test_cross_client_start_does_not_land(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    own_start = lims_app_client.post(
        f"/v1/lims-run-checklist-steps/{world['steps']['own_start']}/start",
        headers=headers,
    )
    assert own_start.status_code == 200, own_start.text
    assert own_start.json()["id"] == str(world["steps"]["own_start"])
    assert _step_row(migrated_engine, world["steps"]["own_start"])[1] == "in_process"

    start = lims_app_client.post(
        f"/v1/lims-run-checklist-steps/{world['steps']['victim_start']}/start",
        headers=headers,
    )
    _assert_hidden(start, world["victim_note"])
    assert _step_row(migrated_engine, world["steps"]["victim_start"])[1] == "queued"
    assert _step_row(migrated_engine, world["steps"]["own_start"])[1] == "in_process"


def test_cross_client_complete_does_not_land(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    own_complete = lims_app_client.post(
        f"/v1/lims-run-checklist-steps/{world['steps']['own_complete']}/complete",
        headers=headers,
    )
    assert own_complete.status_code == 200, own_complete.text
    assert own_complete.json()["id"] == str(world["steps"]["own_complete"])
    assert _step_row(migrated_engine, world["steps"]["own_complete"])[1] == "complete"

    complete = lims_app_client.post(
        f"/v1/lims-run-checklist-steps/{world['steps']['victim_complete']}/complete",
        headers=headers,
    )
    _assert_hidden(complete, world["victim_note"])
    assert _step_row(migrated_engine, world["steps"]["victim_complete"])[1] == "in_process"
    assert _step_row(migrated_engine, world["steps"]["own_complete"])[1] == "complete"


def test_cross_client_fail_does_not_land(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    own_fail = lims_app_client.post(
        f"/v1/lims-run-checklist-steps/{world['steps']['own_fail']}/fail",
        headers=headers,
    )
    assert own_fail.status_code == 200, own_fail.text
    assert own_fail.json()["id"] == str(world["steps"]["own_fail"])
    assert _step_row(migrated_engine, world["steps"]["own_fail"])[1] == "failed"

    fail = lims_app_client.post(
        f"/v1/lims-run-checklist-steps/{world['steps']['victim_fail']}/fail",
        headers=headers,
    )
    _assert_hidden(fail, world["victim_note"])
    assert _step_row(migrated_engine, world["steps"]["victim_fail"])[1] == "queued"
    assert _step_row(migrated_engine, world["steps"]["own_fail"])[1] == "failed"


def test_cross_client_add_step_does_not_land(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    own_added = lims_app_client.post(
        f"/v1/lims-run-checklists/{world['own_add']}/steps",
        headers=headers,
        json={"name": f"OwnAdded{world['suffix']}", "description": "added", "sort_order": 1},
    )
    assert own_added.status_code == 201, own_added.text
    assert own_added.json()["checklist_id"] == str(world["own_add"])
    assert _step_count(migrated_engine, world["own_add"]) == 1

    added = lims_app_client.post(
        f"/v1/lims-run-checklists/{world['victim_add']}/steps",
        headers=headers,
        json={"name": "should-not-add", "description": STOLEN_NOTE, "sort_order": 1},
    )
    _assert_hidden(added, world["add_name"], STOLEN_NOTE)
    assert _step_count(migrated_engine, world["victim_add"]) == 0
    assert _step_count(migrated_engine, world["own_add"]) == 1


def test_cross_client_delete_does_not_land(lims_app_client, checklist_world, migrated_engine):
    world = checklist_world
    headers = _attacker_headers(world)
    own_deleted = lims_app_client.delete(
        f"/v1/lims-run-checklists/{world['own_delete']}",
        headers=headers,
    )
    assert own_deleted.status_code == 204, own_deleted.text
    assert _checklist_row(migrated_engine, world["own_delete"]) is None

    deleted = lims_app_client.delete(
        f"/v1/lims-run-checklists/{world['victim_delete']}",
        headers=headers,
    )
    _assert_hidden(deleted, world["delete_name"])
    assert _checklist_row(migrated_engine, world["victim_delete"]) is not None
    assert _checklist_row(migrated_engine, world["own_delete"]) is None
