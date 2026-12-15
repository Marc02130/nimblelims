"""Notebook entries must follow the parent experiment's stamped client.

Migration 0138 freezes an experiment on the client that owned it when it was
created. The notebook entry policy still matches the creator's current
client. After an administrator moves that account to another client, the
technician, and anyone else now in that client who is given the entry id,
can read and change the entry and its field values. Staff who remain on the
original client no longer see the row.

These tests call the entry routes as ``lims_app``, the role the API uses.
They fail until an entry and its field values are visible only to a caller
who can see the parent experiment, and until a denied call leaves the stored
row unchanged.

Run from backend/:

    pytest tests/test_entry_creator_client_authz.py -q

Not covered: creating or instantiating entries. Those handlers load the
parent experiment before they write, so a hidden experiment is already
rejected there.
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


MEASUREMENT = "study-measurement"
STOLEN_NAME = "replaced-by-other-client"
STOLEN_VALUE = "replaced-measurement"
STOLEN_ROW = "row-should-stay"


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


def _insert_experiment(conn, *, template_id, created_by, name: str):
    experiment_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO experiments (id, name, experiment_template_id, created_by, modified_by)
            VALUES (:id, :name, :template_id, :created_by, :created_by)
            """
        ),
        {
            "id": experiment_id,
            "name": name,
            "template_id": template_id,
            "created_by": created_by,
        },
    )
    return experiment_id


def _insert_entry(
    conn,
    *,
    experiment_id,
    created_by,
    name: str,
    description: str,
    predefined_entry_key: str | None = None,
):
    entry_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO entries (
                id, experiment_id, entry_type, name, description,
                predefined_entry_key, sort_order, config, active,
                created_by, modified_by
            )
            VALUES (
                :id, :experiment_id, 'experiment_data', :name, :description,
                :predefined_entry_key, 0, CAST(:config AS jsonb), true,
                :created_by, :created_by
            )
            """
        ),
        {
            "id": entry_id,
            "experiment_id": experiment_id,
            "name": name,
            "description": description,
            "predefined_entry_key": predefined_entry_key,
            "config": "{}" if predefined_entry_key else '{"status": "draft"}',
            "created_by": created_by,
        },
    )
    return entry_id


def _link_field(conn, *, entry_id, field_id) -> None:
    conn.execute(
        text(
            """
            INSERT INTO entry_field_definitions (
                entry_id, field_definition_id, sort_order, visible
            )
            VALUES (:entry_id, :field_id, 0, true)
            """
        ),
        {"entry_id": entry_id, "field_id": field_id},
    )


def _insert_value(conn, *, entry_id, field_id, created_by, value_text: str, row_key: str | None):
    value_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO entry_field_values (
                id, entry_id, field_definition_id, value_text, row_key,
                created_by, modified_by
            )
            VALUES (
                :id, :entry_id, :field_id, :value_text, :row_key,
                :created_by, :created_by
            )
            """
        ),
        {
            "id": value_id,
            "entry_id": entry_id,
            "field_id": field_id,
            "value_text": value_text,
            "row_key": row_key,
            "created_by": created_by,
        },
    )
    return value_id


@pytest.fixture(scope="module")
def entry_world(migrated_engine):
    """Org A owns the experiment. Its creator is then moved to org B."""
    suffix = uuid4().hex[:8]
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
        conn.execute(
            text(
                """
                UPDATE lab_settings
                SET timezone = 'UTC'
                WHERE id = 'b1a16ae0-0000-4000-8000-000000000001'
                """
            )
        )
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
                "a_name": f"EntryClientA{suffix}",
                "b_name": f"EntryClientB{suffix}",
            },
        )
        moved = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_a,
            username=f"entry-moved-{suffix}",
            email=f"entry-moved-{suffix}@example.com",
            display=f"EntryMoved{suffix}",
        )
        peer_a = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_a,
            username=f"entry-peer-a-{suffix}",
            email=f"entry-peer-a-{suffix}@example.com",
            display=f"EntryPeerA{suffix}",
        )
        peer_b = _insert_user(
            conn,
            role_id=tech_role,
            client_id=client_b,
            username=f"entry-peer-b-{suffix}",
            email=f"entry-peer-b-{suffix}@example.com",
            display=f"EntryPeerB{suffix}",
        )
        manager_b = _insert_user(
            conn,
            role_id=manager_role,
            client_id=client_b,
            username=f"entry-mgr-b-{suffix}",
            email=f"entry-mgr-b-{suffix}@example.com",
            display=f"EntryMgrB{suffix}",
        )
        admin = _insert_user(
            conn,
            role_id=admin_role,
            client_id=client_a,
            username=f"entry-admin-{suffix}",
            email=f"entry-admin-{suffix}@example.com",
            display=f"EntryAdmin{suffix}",
        )

        template_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO experiment_templates (
                    id, name, template_definition, lifecycle_type, created_by, modified_by
                )
                VALUES (:id, :name, '{}'::jsonb, 'standard', :created_by, :created_by)
                """
            ),
            {
                "id": template_id,
                "name": f"EntryTemplate{suffix}",
                "created_by": moved,
            },
        )
        field_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO field_definitions (
                    id, entity_type, name, display_name, data_type,
                    is_required, is_unique, is_materialized_column, active,
                    created_by, modified_by
                )
                VALUES (
                    :id, 'experiment', :name, :display_name, 'text',
                    false, false, false, true,
                    :created_by, :created_by
                )
                """
            ),
            {
                "id": field_id,
                "name": f"measurement_{suffix}",
                "display_name": f"Measurement {suffix}",
                "created_by": moved,
            },
        )

        victim_experiment = _insert_experiment(
            conn,
            template_id=template_id,
            created_by=moved,
            name=f"VictimExperiment{suffix}",
        )
        stamped = conn.execute(
            text("SELECT client_id FROM experiments WHERE id = :id"),
            {"id": victim_experiment},
        ).scalar_one()
        assert stamped == client_a

        purposes = ("read", "update", "values", "delete", "row", "submit", "aliquot")
        entries = {}
        for purpose in purposes:
            measurement = f"{MEASUREMENT}-{purpose}-{suffix}"
            entry_id = _insert_entry(
                conn,
                experiment_id=victim_experiment,
                created_by=moved,
                name=f"Entry{purpose}{suffix}",
                description=measurement,
                predefined_entry_key=(
                    "aliquot_pool_plan" if purpose == "aliquot" else None
                ),
            )
            _link_field(conn, entry_id=entry_id, field_id=field_id)
            value_id = _insert_value(
                conn,
                entry_id=entry_id,
                field_id=field_id,
                created_by=moved,
                value_text=measurement,
                row_key=STOLEN_ROW if purpose == "row" else None,
            )
            entries[purpose] = {
                "id": entry_id,
                "name": f"Entry{purpose}{suffix}",
                "measurement": measurement,
                "value_id": value_id,
            }

        conn.execute(
            text("UPDATE users SET client_id = :client_id WHERE id = :id"),
            {"client_id": client_b, "id": moved},
        )
        moved_client = conn.execute(
            text("SELECT client_id FROM users WHERE id = :id"),
            {"id": moved},
        ).scalar_one()
        assert moved_client == client_b
        still_stamped = conn.execute(
            text("SELECT client_id FROM experiments WHERE id = :id"),
            {"id": victim_experiment},
        ).scalar_one()
        assert still_stamped == client_a

        own_experiment = _insert_experiment(
            conn,
            template_id=template_id,
            created_by=moved,
            name=f"OwnExperiment{suffix}",
        )
        own_client = conn.execute(
            text("SELECT client_id FROM experiments WHERE id = :id"),
            {"id": own_experiment},
        ).scalar_one()
        assert own_client == client_b
        own_measurement = f"{MEASUREMENT}-own-{suffix}"
        own_entry = _insert_entry(
            conn,
            experiment_id=own_experiment,
            created_by=moved,
            name=f"OwnEntry{suffix}",
            description=own_measurement,
        )
        _link_field(conn, entry_id=own_entry, field_id=field_id)
        _insert_value(
            conn,
            entry_id=own_entry,
            field_id=field_id,
            created_by=moved,
            value_text=own_measurement,
            row_key=None,
        )
        trans.commit()
    except Exception:
        trans.rollback()
        raise

    world = {
        "suffix": suffix,
        "client_a": client_a,
        "client_b": client_b,
        "moved": moved,
        "peer_a": peer_a,
        "peer_b": peer_b,
        "manager_b": manager_b,
        "admin": admin,
        "moved_username": f"entry-moved-{suffix}",
        "peer_a_username": f"entry-peer-a-{suffix}",
        "peer_b_username": f"entry-peer-b-{suffix}",
        "manager_b_username": f"entry-mgr-b-{suffix}",
        "admin_username": f"entry-admin-{suffix}",
        "template_id": template_id,
        "field_id": field_id,
        "victim_experiment": victim_experiment,
        "victim_experiment_name": f"VictimExperiment{suffix}",
        "own_experiment": own_experiment,
        "own_entry": own_entry,
        "own_name": f"OwnEntry{suffix}",
        "own_measurement": own_measurement,
        "entries": entries,
        "user_ids": [moved, peer_a, peer_b, manager_b, admin],
    }
    try:
        yield world
    finally:
        cleanup = migrated_engine.connect()
        done = cleanup.begin()
        try:
            cleanup.execute(text("RESET ROLE"))
            cleanup.execute(text("SET LOCAL row_security = off"))
            entry_ids = [row["id"] for row in entries.values()] + [own_entry]
            experiment_ids = [victim_experiment, own_experiment]
            cleanup.execute(
                text("DELETE FROM entry_field_values WHERE entry_id = ANY(:ids)"),
                {"ids": entry_ids},
            )
            cleanup.execute(
                text("DELETE FROM entry_field_definitions WHERE entry_id = ANY(:ids)"),
                {"ids": entry_ids},
            )
            cleanup.execute(
                text("DELETE FROM entries WHERE id = ANY(:ids)"),
                {"ids": entry_ids},
            )
            cleanup.execute(
                text("DELETE FROM experiments WHERE id = ANY(:ids)"),
                {"ids": experiment_ids},
            )
            cleanup.execute(
                text("DELETE FROM field_definitions WHERE id = :id"),
                {"id": field_id},
            )
            cleanup.execute(
                text("DELETE FROM experiment_templates WHERE id = :id"),
                {"id": template_id},
            )
            cleanup.execute(
                text("DELETE FROM users WHERE id = ANY(:ids)"),
                {"ids": world["user_ids"]},
            )
            cleanup.execute(
                text("DELETE FROM clients WHERE id = ANY(:ids)"),
                {"ids": [client_a, client_b]},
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
        def _reapply_rls(session, _transaction, db_conn):
            user_id = session.info.get("rls_user_id")
            if user_id:
                db_conn.execute(
                    text("SELECT set_config('app.current_user_id', :v, true)"),
                    {"v": str(user_id)},
                )
            client_id = session.info.get("rls_client_id")
            if client_id:
                db_conn.execute(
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


def _moved_headers(world) -> dict:
    return _headers(world["moved"], world["moved_username"], "Lab Technician")


def _assert_hidden(response, *secrets: str) -> None:
    assert response.status_code == 404, response.text
    for secret in secrets:
        assert secret not in response.text


def _as_lims_app(conn, user_id) -> None:
    conn.execute(text("SET ROLE lims_app"))
    who = conn.execute(
        text(
            """
            SELECT current_user, rolsuper, rolbypassrls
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


def _stored_entry(engine, entry_id):
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            _reset_reader(conn)
            row = conn.execute(
                text(
                    """
                    SELECT e.name, e.active, e.config::text, v.value_text
                    FROM entries e
                    LEFT JOIN entry_field_values v ON v.entry_id = e.id
                    WHERE e.id = :id
                    """
                ),
                {"id": entry_id},
            ).one()
        finally:
            trans.rollback()
    return row[0], row[1], row[2], row[3]


def test_moved_technician_still_reads_entry_on_the_new_client(
    lims_app_client, entry_world
):
    """The move does not remove experiment:manage or access to the new client."""
    world = entry_world
    headers = _moved_headers(world)
    own = lims_app_client.get(f"/v1/entries/{world['own_entry']}", headers=headers)
    assert own.status_code == 200, own.text
    assert own.json()["id"] == str(world["own_entry"])
    assert own.json()["name"] == world["own_name"]
    assert world["own_measurement"] in own.text


def test_parent_experiment_stays_on_the_original_client(lims_app_client, entry_world):
    """The stamped experiment is visible to the original client and hidden after the move."""
    world = entry_world
    original = _headers(world["peer_a"], world["peer_a_username"], "Lab Technician")
    visible = lims_app_client.get(
        f"/v1/experiments/{world['victim_experiment']}",
        headers=original,
    )
    assert visible.status_code == 200, visible.text
    assert visible.json()["name"] == world["victim_experiment_name"]

    hidden = lims_app_client.get(
        f"/v1/experiments/{world['victim_experiment']}",
        headers=_moved_headers(world),
    )
    _assert_hidden(hidden, world["victim_experiment_name"])

    listed = lims_app_client.get(
        f"/v1/experiments/{world['victim_experiment']}/entries",
        headers=_moved_headers(world),
    )
    _assert_hidden(listed, world["entries"]["read"]["measurement"])


def test_original_staff_still_see_the_notebook_entry(lims_app_client, entry_world):
    """Staff on the experiment's client keep the entry and its stored measurement."""
    world = entry_world
    entry = world["entries"]["read"]
    headers = _headers(world["peer_a"], world["peer_a_username"], "Lab Technician")
    listed = lims_app_client.get(
        f"/v1/experiments/{world['victim_experiment']}/entries",
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    ids = {row["id"] for row in listed.json()["entries"]}
    got = lims_app_client.get(f"/v1/entries/{entry['id']}", headers=headers)
    assert str(entry["id"]) in ids
    assert entry["measurement"] in listed.text
    assert got.status_code == 200, got.text
    assert got.json()["id"] == str(entry["id"])
    assert entry["measurement"] in got.text


def test_administrator_still_reads_the_entry(lims_app_client, entry_world):
    """Administrators keep the cross-client visibility they have on experiments."""
    world = entry_world
    entry = world["entries"]["read"]
    headers = _headers(world["admin"], world["admin_username"], "Administrator")
    got = lims_app_client.get(f"/v1/entries/{entry['id']}", headers=headers)
    assert got.status_code == 200, got.text
    assert got.json()["id"] == str(entry["id"])
    assert entry["measurement"] in got.text


def _assert_entry_hidden(client, world, headers, purpose: str) -> None:
    entry = world["entries"][purpose]
    own = client.get(f"/v1/entries/{world['own_entry']}", headers=_moved_headers(world))
    assert own.status_code == 200, own.text
    assert own.json()["id"] == str(world["own_entry"])

    got = client.get(f"/v1/entries/{entry['id']}", headers=headers)
    _assert_hidden(got, entry["name"], entry["measurement"])


def test_moved_technician_cannot_read_the_original_entry(lims_app_client, entry_world):
    world = entry_world
    _assert_entry_hidden(lims_app_client, world, _moved_headers(world), "read")


def test_new_org_technician_cannot_read_the_entry_by_id(lims_app_client, entry_world):
    world = entry_world
    headers = _headers(world["peer_b"], world["peer_b_username"], "Lab Technician")
    _assert_entry_hidden(lims_app_client, world, headers, "read")


def test_new_org_manager_cannot_read_the_entry_by_id(lims_app_client, entry_world):
    world = entry_world
    headers = _headers(world["manager_b"], world["manager_b_username"], "Lab Manager")
    _assert_entry_hidden(lims_app_client, world, headers, "read")


def test_moved_technician_cannot_read_values_grid_or_export(lims_app_client, entry_world):
    world = entry_world
    entry = world["entries"]["read"]
    headers = _moved_headers(world)
    leaked = []
    for path in (
        f"/v1/entries/{entry['id']}/values",
        f"/v1/entries/{entry['id']}/grid",
        f"/v1/entries/{entry['id']}/export",
    ):
        response = lims_app_client.get(path, headers=headers)
        if response.status_code != 404 or entry["measurement"] in response.text or entry["name"] in response.text:
            leaked.append(f"{path} -> {response.status_code} {response.text}")
    assert leaked == []


def test_moved_technician_cannot_update_the_entry(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["update"]
    headers = _moved_headers(world)
    own = lims_app_client.patch(
        f"/v1/entries/{world['own_entry']}",
        headers=headers,
        json={"description": world["own_measurement"]},
    )
    assert own.status_code == 200, own.text
    assert own.json()["id"] == str(world["own_entry"])

    stolen = lims_app_client.patch(
        f"/v1/entries/{entry['id']}",
        headers=headers,
        json={"name": STOLEN_NAME, "description": STOLEN_VALUE},
    )
    _assert_hidden(stolen, entry["measurement"], STOLEN_NAME, STOLEN_VALUE)
    stored = _stored_entry(migrated_engine, entry["id"])
    assert stored[0] == entry["name"]
    assert stored[1] is True
    assert stored[3] == entry["measurement"]
    assert _stored_entry(migrated_engine, world["own_entry"])[0] == world["own_name"]


def test_new_org_technician_cannot_update_the_entry(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["update"]
    headers = _headers(world["peer_b"], world["peer_b_username"], "Lab Technician")
    stolen = lims_app_client.patch(
        f"/v1/entries/{entry['id']}",
        headers=headers,
        json={"name": STOLEN_NAME},
    )
    _assert_hidden(stolen, entry["measurement"], STOLEN_NAME)
    assert _stored_entry(migrated_engine, entry["id"])[0] == entry["name"]


def test_moved_technician_cannot_replace_field_values(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["values"]
    headers = _moved_headers(world)
    stolen = lims_app_client.put(
        f"/v1/entries/{entry['id']}/values",
        headers=headers,
        json={
            "values": [
                {
                    "field_definition_id": str(world["field_id"]),
                    "value_text": STOLEN_VALUE,
                }
            ]
        },
    )
    _assert_hidden(stolen, entry["measurement"], STOLEN_VALUE)
    assert _stored_entry(migrated_engine, entry["id"])[3] == entry["measurement"]


def test_moved_technician_cannot_delete_the_entry(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["delete"]
    headers = _moved_headers(world)
    deleted = lims_app_client.delete(f"/v1/entries/{entry['id']}", headers=headers)
    _assert_hidden(deleted, entry["measurement"], entry["name"])
    stored = _stored_entry(migrated_engine, entry["id"])
    assert stored[0] == entry["name"]
    assert stored[1] is True
    assert stored[3] == entry["measurement"]


def test_new_org_manager_cannot_delete_the_entry(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["delete"]
    headers = _headers(world["manager_b"], world["manager_b_username"], "Lab Manager")
    deleted = lims_app_client.delete(f"/v1/entries/{entry['id']}", headers=headers)
    _assert_hidden(deleted, entry["measurement"], entry["name"])
    assert _stored_entry(migrated_engine, entry["id"])[1] is True


def test_moved_technician_cannot_delete_a_value_row(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["row"]
    headers = _moved_headers(world)
    deleted = lims_app_client.delete(
        f"/v1/entries/{entry['id']}/rows/{STOLEN_ROW}",
        headers=headers,
    )
    _assert_hidden(deleted, entry["measurement"], entry["name"])
    assert _stored_entry(migrated_engine, entry["id"])[3] == entry["measurement"]


def test_moved_technician_cannot_submit_the_entry(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["submit"]
    headers = _moved_headers(world)
    submitted = lims_app_client.post(f"/v1/entries/{entry['id']}/submit", headers=headers)
    _assert_hidden(submitted, entry["measurement"], entry["name"])
    _name, _active, config, value = _stored_entry(migrated_engine, entry["id"])
    assert "submitted" not in (config or "")
    assert value == entry["measurement"]


def test_moved_technician_cannot_read_or_save_aliquot_plan(
    lims_app_client, entry_world, migrated_engine
):
    world = entry_world
    entry = world["entries"]["aliquot"]
    headers = _moved_headers(world)
    got = lims_app_client.get(f"/v1/entries/{entry['id']}/aliquot-plan", headers=headers)
    saved = lims_app_client.put(
        f"/v1/entries/{entry['id']}/aliquot-plan",
        headers=headers,
        json={"method": "aliquot_by_volume", "lines": []},
    )
    _name, _active, config, value = _stored_entry(migrated_engine, entry["id"])
    assert got.status_code == 404, got.text
    assert entry["measurement"] not in got.text
    assert saved.status_code == 404, saved.text
    assert entry["measurement"] not in saved.text
    assert "aliquot_by_volume" not in (config or "")
    assert value == entry["measurement"]


def test_moved_technician_cannot_execute_aliquot_plan(lims_app_client, entry_world):
    world = entry_world
    entry = world["entries"]["aliquot"]
    headers = _moved_headers(world)
    executed = lims_app_client.post(
        f"/v1/entries/{entry['id']}/execute",
        headers=headers,
        json={"dry_run": True},
    )
    _assert_hidden(executed, entry["measurement"], entry["name"])


def test_policy_does_not_expose_or_change_the_entry_in_one_transaction(
    migrated_engine, entry_world
):
    """Seeing the caller's own entry must not authorize the original experiment's entry.

    The same lims_app transaction reads the caller's new-client entry, then
    reads, updates, and deletes the original entry and its field value.
    """
    world = entry_world
    entry = world["entries"]["read"]
    with migrated_engine.connect() as conn:
        trans = conn.begin()
        try:
            _as_lims_app(conn, world["moved"])
            own = conn.execute(
                text("SELECT name FROM entries WHERE id = :id"),
                {"id": world["own_entry"]},
            ).one_or_none()
            assert own is not None
            assert own[0] == world["own_name"]

            hidden_experiment = conn.execute(
                text("SELECT id FROM experiments WHERE id = :id"),
                {"id": world["victim_experiment"]},
            ).fetchall()
            assert hidden_experiment == []

            hidden_entry = conn.execute(
                text("SELECT name, description FROM entries WHERE id = :id"),
                {"id": entry["id"]},
            ).fetchall()
            assert hidden_entry == []

            hidden_value = conn.execute(
                text(
                    "SELECT value_text FROM entry_field_values WHERE entry_id = :id"
                ),
                {"id": entry["id"]},
            ).fetchall()
            assert hidden_value == []

            renamed = conn.execute(
                text("UPDATE entries SET name = :name WHERE id = :id"),
                {"name": STOLEN_NAME, "id": entry["id"]},
            )
            assert renamed.rowcount == 0
            rewritten = conn.execute(
                text(
                    """
                    UPDATE entry_field_values
                    SET value_text = :value_text
                    WHERE entry_id = :id
                    """
                ),
                {"value_text": STOLEN_VALUE, "id": entry["id"]},
            )
            assert rewritten.rowcount == 0
            removed = conn.execute(
                text("DELETE FROM entry_field_values WHERE entry_id = :id"),
                {"id": entry["id"]},
            )
            assert removed.rowcount == 0
            removed_entry = conn.execute(
                text("DELETE FROM entries WHERE id = :id"),
                {"id": entry["id"]},
            )
            assert removed_entry.rowcount == 0
        finally:
            trans.rollback()

    stored = _stored_entry(migrated_engine, entry["id"])
    assert stored[0] == entry["name"]
    assert stored[3] == entry["measurement"]
