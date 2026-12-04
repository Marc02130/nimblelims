"""Cross-tenant names on records row-level security hides.

A lab manager who belongs to one client organization must be able to save an
experiment template, experiment, LIMS run, ELN process definition, ELN
process, client project, project, or sample under a name another organization
already stored. The two rows stay separate. A second save of a name this
caller can already read is still refused.

These tests fail while ``name`` is unique for the whole database. A lookup
that repeats the caller's visible rows still misses the hidden row, and the
insert still hits that index, so the other organization either learns the
name is taken or is blocked from using it.

Not covered here:
- ELN step start passes a caller-supplied name into
  ``ExperimentService.create_experiment``. The experiment case below is that
  insert.
- Atomic receive, aliquot, and batch QC mint the sample or container name.
  Sponsor ids and tube barcodes are covered by
  ``test_cross_tenant_identifier_oracle.py``.
- Catalog tables with no client policy (analyses, lists, units) are meant to
  share one name across the lab. ELN process definitions are the lab SOP
  catalog (migration 0074): every lab role that can manage experiments can
  read them, so a shared name there is not a hidden-row leak.
- POST /projects for a lab manager outside the system client is rejected by
  the project policy before the name index is consulted. Renaming a project
  the caller already holds is the path that reaches the index, covered below.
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
ROLE = "Lab Manager"


def _headers(user_id, username: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": ROLE,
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


def _names(engine, table: str, name: str) -> int:
    return int(
        _super(
            engine,
            f"SELECT count(*) FROM {table} WHERE name = :name",
            {"name": name},
        )
        or 0
    )


def _created_id(response) -> str:
    body = response.json()
    if isinstance(body, list):
        assert len(body) == 1, body
        body = body[0]
    return str(body["id"])


def _actor(world, who: str) -> dict:
    return {
        "who": who,
        "user": world[who],
        "username": world[f"{who}_username"],
        "client": world[f"{who}_client"],
        "project": world[f"{who}_project"],
    }


def _sample_body(world, actor, name):
    return {
        "name": name,
        "sample_type": world["sample_type"],
        "status": world["status"],
        "project_id": actor["project"],
    }


def _accession_body(world, actor, name):
    return {
        "name": name,
        "due_date": "2020-02-01T00:00:00",
        "received_date": "2020-01-15T00:00:00",
        "sample_type": world["sample_type"],
        "matrix": world["matrix"],
        "client_id": actor["client"],
        "project_id": actor["project"],
        "assigned_tests": [],
    }


def _bulk_body(world, actor, name):
    # The tube barcode is different for each caller. This case is the sample
    # name; tube barcodes are covered by test_cross_tenant_identifier_oracle.
    return {
        "due_date": "2020-02-01T00:00:00",
        "received_date": "2020-01-15T00:00:00",
        "sample_type": world["sample_type"],
        "matrix": world["matrix"],
        "client_id": actor["client"],
        "project_id": actor["project"],
        "container_type_id": world["tube"],
        "assigned_tests": [],
        "uniques": [
            {
                "name": name,
                "container_name": f"tube-{name}-{actor['who']}",
            }
        ],
    }


def _client_project_body(world, actor, name):
    del world
    return {"name": name, "client_id": actor["client"]}


def _named_body(world, actor, name):
    del world, actor
    return {"name": name}


def _template_body(world, actor, name):
    del world, actor
    return {"name": name, "template_definition": {}}


def _run_body(world, actor, name):
    del actor
    return {"name": name, "analysis_id": world["analysis"]}


# table is the relation whose name must be allowed once per owning client.
RESOURCES = [
    {
        "key": "experiment_template",
        "table": "experiment_templates",
        "create": "/v1/experiment-templates",
        "item": "/v1/experiment-templates/{id}",
        "body": _template_body,
        "created": 201,
    },
    {
        "key": "experiment",
        "table": "experiments",
        "create": "/v1/experiments",
        "item": "/v1/experiments/{id}",
        "body": _named_body,
        "created": 201,
    },
    {
        "key": "lims_run",
        "table": "lims_runs",
        "create": "/v1/lims-runs",
        "item": "/v1/lims-runs/{id}",
        "body": _run_body,
        "created": 201,
    },
    {
        "key": "eln_process",
        "table": "eln_processes",
        "create": "/v1/eln-processes",
        "item": "/v1/eln-processes/{id}",
        "body": _named_body,
        "created": 201,
    },
    {
        "key": "client_project",
        "table": "client_projects",
        "create": "/client-projects",
        "item": "/client-projects/{id}",
        "body": _client_project_body,
        "created": 201,
    },
    {
        "key": "sample",
        "table": "samples",
        "create": "/samples/",
        "item": "/samples/{id}",
        "body": _sample_body,
        "created": 200,
    },
    {
        "key": "sample_accession",
        "table": "samples",
        "create": "/samples/accession",
        "item": "/samples/{id}",
        "body": _accession_body,
        "created": 200,
        "rename": False,
    },
    {
        "key": "sample_bulk_accession",
        "table": "samples",
        "create": "/samples/bulk-accession",
        "item": "/samples/{id}",
        "body": _bulk_body,
        "created": 201,
        "rename": False,
    },
]


def _post(client, world, who, spec, name):
    actor = _actor(world, who)
    return client.post(
        spec["create"],
        json=spec["body"](world, actor, name),
        headers=_headers(actor["user"], actor["username"]),
    )


def _get(client, world, who, spec, item_id):
    actor = _actor(world, who)
    return client.get(
        spec["item"].format(id=item_id),
        headers=_headers(actor["user"], actor["username"]),
    )


def _patch_name(client, world, who, spec, item_id, name):
    actor = _actor(world, who)
    return client.patch(
        spec["item"].format(id=item_id),
        json={"name": name},
        headers=_headers(actor["user"], actor["username"]),
    )


@pytest.fixture
def name_world(migrated_engine):
    """Two customer clients, each with a lab manager, project, and list ids."""
    tag = uuid4().hex[:10]
    ids = {
        "attacker": str(uuid4()),
        "victim": str(uuid4()),
        "attacker_client": str(uuid4()),
        "victim_client": str(uuid4()),
        "attacker_project": str(uuid4()),
        "attacker_project_2": str(uuid4()),
        "victim_project": str(uuid4()),
        "tube": str(uuid4()),
        "analysis": str(uuid4()),
        "attacker_username": f"nm_atk_{tag}",
        "victim_username": f"nm_vic_{tag}",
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
        role_id = conn.execute(
            text("SELECT id::text FROM roles WHERE name = :name"),
            {"name": ROLE},
        ).scalar()
        assert sample_type and matrix and status_id and project_status and role_id
        ids.update(
            {
                "sample_type": sample_type,
                "matrix": matrix,
                "status": status_id,
                "project_status": project_status,
            }
        )
        for key, name, abbr in (
            ("attacker_client", f"Name Atk {tag}", f"NA{tag[:6]}"),
            ("victim_client", f"Name Vic {tag}", f"NV{tag[:6]}"),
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
        ids["attacker_project_name"] = f"Name Atk Project {tag}"
        ids["attacker_project_2_name"] = f"Name Atk Project 2 {tag}"
        ids["victim_project_name"] = f"Name Vic Project {tag}"
        for key, client_key, name_key in (
            ("attacker_project", "attacker_client", "attacker_project_name"),
            ("attacker_project_2", "attacker_client", "attacker_project_2_name"),
            ("victim_project", "victim_client", "victim_project_name"),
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
                    "name": ids[name_key],
                    "client": ids[client_key],
                    "status": project_status,
                },
            )
        for project_key, user_key in (
            ("attacker_project", "attacker"),
            ("attacker_project_2", "attacker"),
            ("victim_project", "victim"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO project_users (project_id, user_id, granted_at)
                    VALUES (CAST(:project AS uuid), CAST(:user AS uuid), NOW())
                    """
                ),
                {"project": ids[project_key], "user": ids[user_key]},
            )
        conn.execute(
            text(
                """
                INSERT INTO container_types (
                    id, name, description, active, capacity, material, rows, columns
                )
                VALUES (CAST(:id AS uuid), :name, '', true, 5, 'plastic', 1, 1)
                """
            ),
            {"id": ids["tube"], "name": f"Name Tube {tag}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO analyses (id, name, description, active, custom_attributes)
                VALUES (CAST(:id AS uuid), :name, '', true, '{}'::jsonb)
                """
            ),
            {"id": ids["analysis"], "name": f"Name Analysis {tag}"},
        )
    remember_lab_zone("UTC")
    yield ids
    prefix = f"%{tag}%"
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        scope = {"prefix": prefix}
        conn.execute(
            text(
                """
                DELETE FROM contents
                WHERE sample_id IN (SELECT id FROM samples WHERE name LIKE :prefix)
                   OR container_id IN (SELECT id FROM containers WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM tests
                WHERE sample_id IN (SELECT id FROM samples WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(text("DELETE FROM samples WHERE name LIKE :prefix"), scope)
        conn.execute(text("DELETE FROM containers WHERE name LIKE :prefix"), scope)
        conn.execute(
            text(
                """
                DELETE FROM experiment_sample_executions
                WHERE experiment_id IN (SELECT id FROM experiments WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM experiment_details
                WHERE experiment_id IN (SELECT id FROM experiments WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM eln_process_steps
                WHERE process_id IN (SELECT id FROM eln_processes WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(text("DELETE FROM eln_processes WHERE name LIKE :prefix"), scope)
        conn.execute(
            text(
                """
                DELETE FROM eln_process_definition_steps
                WHERE process_definition_id IN (
                    SELECT id FROM eln_process_definitions WHERE name LIKE :prefix
                )
                """
            ),
            scope,
        )
        conn.execute(
            text("DELETE FROM eln_process_definitions WHERE name LIKE :prefix"),
            scope,
        )
        conn.execute(text("DELETE FROM lims_runs WHERE name LIKE :prefix"), scope)
        conn.execute(text("DELETE FROM experiments WHERE name LIKE :prefix"), scope)
        conn.execute(
            text("DELETE FROM experiment_templates WHERE name LIKE :prefix"),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM project_users
                WHERE project_id IN (
                    SELECT id FROM projects
                    WHERE name LIKE :prefix
                       OR client_id IN (
                            SELECT id FROM clients WHERE name LIKE :prefix
                       )
                )
                """
            ),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM projects
                WHERE name LIKE :prefix
                   OR client_id IN (SELECT id FROM clients WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(
            text(
                """
                DELETE FROM client_projects
                WHERE name LIKE :prefix
                   OR client_id IN (SELECT id FROM clients WHERE name LIKE :prefix)
                """
            ),
            scope,
        )
        conn.execute(text("DELETE FROM analyses WHERE name LIKE :prefix"), scope)
        conn.execute(text("DELETE FROM container_types WHERE name LIKE :prefix"), scope)
        conn.execute(text("DELETE FROM users WHERE username LIKE :prefix"), scope)
        conn.execute(text("DELETE FROM clients WHERE name LIKE :prefix"), scope)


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


def _label(world, spec, kind: str) -> str:
    return f"nm-{world['tag']}-{spec['key']}-{kind}"


@pytest.mark.parametrize("spec", RESOURCES, ids=[item["key"] for item in RESOURCES])
def test_hidden_name_is_saved_for_the_callers_own_client(
    lims_app_client, name_world, migrated_engine, spec
):
    """A name stored for the other client is saved again, and stays hidden."""
    hidden = _label(name_world, spec, "hidden")
    victim = _post(lims_app_client, name_world, "victim", spec, hidden)
    assert victim.status_code == spec["created"], victim.text
    victim_id = _created_id(victim)

    blocked = _get(lims_app_client, name_world, "attacker", spec, victim_id)
    assert blocked.status_code == 404, blocked.text
    assert hidden not in blocked.text

    saved = _post(lims_app_client, name_world, "attacker", spec, hidden)
    assert saved.status_code == spec["created"], saved.text
    attacker_id = _created_id(saved)
    assert attacker_id != victim_id
    assert _names(migrated_engine, spec["table"], hidden) == 2

    still_hidden = _get(lims_app_client, name_world, "attacker", spec, victim_id)
    assert still_hidden.status_code == 404, still_hidden.text
    victim_still = _get(lims_app_client, name_world, "victim", spec, victim_id)
    assert victim_still.status_code == 200, victim_still.text
    assert victim_still.json()["name"] == hidden

    duplicate = _post(lims_app_client, name_world, "attacker", spec, hidden)
    assert duplicate.status_code >= 400, duplicate.text
    assert _names(migrated_engine, spec["table"], hidden) == 2


@pytest.mark.parametrize("spec", RESOURCES, ids=[item["key"] for item in RESOURCES])
def test_saving_a_name_does_not_reserve_it_for_the_other_client(
    lims_app_client, name_world, migrated_engine, spec
):
    """The first client to save a free name does not block the other client."""
    fresh = _label(name_world, spec, "fresh")
    first = _post(lims_app_client, name_world, "attacker", spec, fresh)
    assert first.status_code == spec["created"], first.text
    second = _post(lims_app_client, name_world, "victim", spec, fresh)
    assert second.status_code == spec["created"], second.text
    assert _created_id(first) != _created_id(second)
    assert _names(migrated_engine, spec["table"], fresh) == 2


RENAMEABLE = [item for item in RESOURCES if item.get("rename", True)]


@pytest.mark.parametrize("spec", RENAMEABLE, ids=[item["key"] for item in RENAMEABLE])
def test_rename_to_a_hidden_name_keeps_both_rows(
    lims_app_client, name_world, migrated_engine, spec
):
    """Renaming onto a hidden name saves this client's row and leaves the other."""
    hidden = _label(name_world, spec, "rename-hidden")
    own = _label(name_world, spec, "rename-own")
    victim = _post(lims_app_client, name_world, "victim", spec, hidden)
    assert victim.status_code == spec["created"], victim.text
    victim_id = _created_id(victim)
    created = _post(lims_app_client, name_world, "attacker", spec, own)
    assert created.status_code == spec["created"], created.text
    attacker_id = _created_id(created)

    renamed = _patch_name(
        lims_app_client, name_world, "attacker", spec, attacker_id, hidden
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["id"] == attacker_id
    assert renamed.json()["name"] == hidden
    assert _names(migrated_engine, spec["table"], hidden) == 2
    assert _names(migrated_engine, spec["table"], own) == 0

    still_hidden = _get(lims_app_client, name_world, "attacker", spec, victim_id)
    assert still_hidden.status_code == 404, still_hidden.text
    victim_still = _get(lims_app_client, name_world, "victim", spec, victim_id)
    assert victim_still.status_code == 200, victim_still.text
    assert victim_still.json()["name"] == hidden

    taken = _patch_name(
        lims_app_client, name_world, "attacker", spec, attacker_id, hidden
    )
    # The caller's own row already has this name, so the patch is a no-op or
    # a refusal. It must not delete the other client's row.
    assert taken.status_code < 500, taken.text
    assert _names(migrated_engine, spec["table"], hidden) == 2


def _patch_project(client, world, who, project_id, name):
    actor = _actor(world, who)
    return client.patch(
        f"/projects/{project_id}",
        json={"name": name},
        headers=_headers(actor["user"], actor["username"]),
    )


def test_project_rename_to_a_hidden_name_keeps_both_rows(
    lims_app_client, name_world, migrated_engine
):
    """A project the caller can edit can take a name stored on another client.

    POST /projects never reaches the name index for this caller: the project
    policy rejects the insert. The seeded project is one they are assigned to.
    """
    hidden = name_world["victim_project_name"]
    attacker = _actor(name_world, "attacker")
    blocked = lims_app_client.get(
        f"/projects/{name_world['victim_project']}",
        headers=_headers(attacker["user"], attacker["username"]),
    )
    assert blocked.status_code == 404, blocked.text
    assert hidden not in blocked.text

    renamed = _patch_project(
        lims_app_client,
        name_world,
        "attacker",
        name_world["attacker_project"],
        hidden,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["id"] == name_world["attacker_project"]
    assert _names(migrated_engine, "projects", hidden) == 2

    still_hidden = lims_app_client.get(
        f"/projects/{name_world['victim_project']}",
        headers=_headers(attacker["user"], attacker["username"]),
    )
    assert still_hidden.status_code == 404, still_hidden.text

    duplicate = _patch_project(
        lims_app_client,
        name_world,
        "attacker",
        name_world["attacker_project_2"],
        hidden,
    )
    assert duplicate.status_code >= 400, duplicate.text
    assert _names(migrated_engine, "projects", hidden) == 2


def test_project_rename_does_not_reserve_the_name(
    lims_app_client, name_world, migrated_engine
):
    fresh = f"nm-{name_world['tag']}-project-fresh"
    first = _patch_project(
        lims_app_client,
        name_world,
        "attacker",
        name_world["attacker_project"],
        fresh,
    )
    assert first.status_code == 200, first.text
    second = _patch_project(
        lims_app_client,
        name_world,
        "victim",
        name_world["victim_project"],
        fresh,
    )
    assert second.status_code == 200, second.text
    assert _names(migrated_engine, "projects", fresh) == 2
