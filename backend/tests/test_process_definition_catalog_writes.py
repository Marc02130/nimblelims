"""Shared process definitions are not writable by experiment:manage alone.

Migration 0074 lets every lab role read ``eln_process_definitions`` and
``eln_process_definition_steps`` (the procedure catalog). The policy is
``FOR ALL``, and ``/v1/eln-process-definitions`` uses ``experiment:manage``
for list, get, patch, add-step, and instantiate. A Lab Technician or Lab
Manager, including one whose client is not the system client, can therefore
rename, describe, deactivate, or extend a definition created by someone else.
``instantiate`` copies the definition's steps into the new process.

These tests fail while that write is allowed. They pass when the same caller
is refused, the stored definition is the one that was requested, and an
administrator can still change the catalog. Reads and instantiate stay open
to ``experiment:manage``.

Not asserted here:
- DELETE of a definition or definition step. No HTTP route issues one.
- POST of a new definition, and the snapshot definition an ad-hoc process
  inserts for its caller. Those inserts were already allowed for the caller's
  own ``created_by`` before 0074.
- PUT ``.../accepted-sample-types``. That table is not the definition row,
  and migration 0124 explicitly grants lab roles its writes.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, create_engine, event, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import create_access_token
from app.database import get_db
from app.main import app
from db.append_only_tables import APPEND_ONLY_REVOKES
from tests.conftest import reset_migrated_engine_sessions

_PREFIX = "authz"
_STEP = "Extraction"
_DESCRIPTION = "Shared preparation"
_TEMPLATE_DEF = {
    "experiment_name": "Catalog authz",
    "protocol_steps": ["a"],
    "transfer_steps": [],
    "result_columns": [],
    "mandatory_review_count": 0,
}


def _token(user_id: uuid.UUID, username: str, role_name: str) -> str:
    return create_access_token(
        {
            "sub": str(user_id),
            "username": username,
            "role": role_name,
            "permissions": [],
            "pwd_epoch": 0,
        }
    )


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _listen_for_rls(session_factory: sessionmaker) -> None:
    """Re-apply the request user after commit, as ``SessionLocal`` does."""

    @event.listens_for(session_factory, "after_begin")
    def _reapply(session, _transaction, connection) -> None:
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


def _delete_owned(conn, sql: str, ids: list[str]) -> None:
    statement = text(sql).bindparams(bindparam("ids", expanding=True))
    conn.execute(statement, {"ids": ids})


def _snapshot(engine, definition_id: str) -> dict[str, Any]:
    """Read the committed definition as the table owner, past RLS."""
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        row = conn.execute(
            text(
                """
                SELECT name, description, active
                FROM eln_process_definitions
                WHERE id = :id
                """
            ),
            {"id": definition_id},
        ).one()
        steps = conn.execute(
            text(
                """
                SELECT name, sort_order
                FROM eln_process_definition_steps
                WHERE process_definition_id = :id
                ORDER BY sort_order, name
                """
            ),
            {"id": definition_id},
        ).fetchall()
    return {
        "name": row.name,
        "description": row.description,
        "active": row.active,
        "steps": [(step.name, step.sort_order) for step in steps],
    }


@pytest.fixture(scope="module")
def catalog(migrated_engine):
    """System administrator plus lab roles that hold experiment:manage only."""
    reset_migrated_engine_sessions(migrated_engine)
    customer_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    client_tech_id = uuid.uuid4()
    client_manager_id = uuid.uuid4()
    system_tech_id = uuid.uuid4()
    user_ids = {
        "admin": admin_id,
        "client_tech": client_tech_id,
        "client_manager": client_manager_id,
        "system_tech": system_tech_id,
    }
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        # start.sh runs ensure_lims_app_role, which grants DML on every table
        # and then revokes the append-only list. Migrations alone leave
        # lims_app without SELECT on users.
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
        conn.execute(
            text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app")
        )
        existing = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT tablename FROM pg_catalog.pg_tables "
                    "WHERE schemaname = 'public'"
                )
            ).all()
        }
        for table, privileges in APPEND_ONLY_REVOKES.items():
            if table not in existing:
                continue
            for privilege in sorted(privileges):
                conn.execute(
                    text(f"REVOKE {privilege} ON TABLE {table} FROM lims_app")
                )
        roles = {
            name: conn.execute(
                text("SELECT id FROM roles WHERE name = :name"),
                {"name": name},
            ).scalar_one()
            for name in ("Administrator", "Lab Manager", "Lab Technician")
        }
        perms = {
            key: set(
                conn.execute(
                    text(
                        """
                        SELECT p.name
                        FROM role_permissions rp
                        JOIN permissions p ON p.id = rp.permission_id
                        JOIN roles r ON r.id = rp.role_id
                        WHERE r.name = :role
                        """
                    ),
                    {"role": role},
                ).scalars()
            )
            for key, role in (
                ("admin", "Administrator"),
                ("client_manager", "Lab Manager"),
                ("client_tech", "Lab Technician"),
                ("system_tech", "Lab Technician"),
            )
        }
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, active, billing_info)
                VALUES (:id, :name, true, '{}')
                """
            ),
            {"id": str(customer_id), "name": f"{_PREFIX}-customer-{customer_id.hex[:8]}"},
        )
        conn.execute(
            text(
                """
                UPDATE lab_settings
                SET timezone = 'UTC'
                WHERE id = 'b1a16ae0-0000-4000-8000-000000000001'
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO users (
                    id, name, username, email, password_hash, role_id, client_id,
                    active, must_change_password, password_epoch
                )
                VALUES
                    (:admin, :admin_name, :admin_user, :admin_email, :locked,
                     :admin_role, :system_client, true, false, 0),
                    (:ctech, :ctech_name, :ctech_user, :ctech_email, :locked,
                     :tech_role, :customer, true, false, 0),
                    (:cmgr, :cmgr_name, :cmgr_user, :cmgr_email, :locked,
                     :mgr_role, :customer, true, false, 0),
                    (:stech, :stech_name, :stech_user, :stech_email, :locked,
                     :tech_role, :system_client, true, false, 0)
                """
            ),
            {
                "locked": "!seed-locked",
                "system_client": str(SYSTEM_CLIENT_ID),
                "customer": str(customer_id),
                "admin_role": str(roles["Administrator"]),
                "tech_role": str(roles["Lab Technician"]),
                "mgr_role": str(roles["Lab Manager"]),
                "admin": str(admin_id),
                "admin_name": f"{_PREFIX}-admin-{admin_id.hex[:8]}",
                "admin_user": f"{_PREFIX}-admin-{admin_id.hex[:8]}",
                "admin_email": f"{_PREFIX}-admin-{admin_id.hex[:8]}@example.com",
                "ctech": str(client_tech_id),
                "ctech_name": f"{_PREFIX}-ctech-{client_tech_id.hex[:8]}",
                "ctech_user": f"{_PREFIX}-ctech-{client_tech_id.hex[:8]}",
                "ctech_email": f"{_PREFIX}-ctech-{client_tech_id.hex[:8]}@example.com",
                "cmgr": str(client_manager_id),
                "cmgr_name": f"{_PREFIX}-cmgr-{client_manager_id.hex[:8]}",
                "cmgr_user": f"{_PREFIX}-cmgr-{client_manager_id.hex[:8]}",
                "cmgr_email": f"{_PREFIX}-cmgr-{client_manager_id.hex[:8]}@example.com",
                "stech": str(system_tech_id),
                "stech_name": f"{_PREFIX}-stech-{system_tech_id.hex[:8]}",
                "stech_user": f"{_PREFIX}-stech-{system_tech_id.hex[:8]}",
                "stech_email": f"{_PREFIX}-stech-{system_tech_id.hex[:8]}@example.com",
            },
        )

    url = migrated_engine.url.render_as_string(hide_password=False)
    app_engine = create_engine(url, poolclass=NullPool)
    app_session = sessionmaker(bind=app_engine, autoflush=False)
    _listen_for_rls(app_session)
    probe = app_session()
    try:
        probe.execute(text("SET ROLE lims_app"))
        flags = probe.execute(
            text(
                """
                SELECT current_user, rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = current_user
                """
            )
        ).one()
        assert tuple(flags) == ("lims_app", False, False)
    finally:
        probe.close()

    usernames = {
        "admin": f"{_PREFIX}-admin-{admin_id.hex[:8]}",
        "client_tech": f"{_PREFIX}-ctech-{client_tech_id.hex[:8]}",
        "client_manager": f"{_PREFIX}-cmgr-{client_manager_id.hex[:8]}",
        "system_tech": f"{_PREFIX}-stech-{system_tech_id.hex[:8]}",
    }
    role_names = {
        "admin": "Administrator",
        "client_tech": "Lab Technician",
        "client_manager": "Lab Manager",
        "system_tech": "Lab Technician",
    }
    actors = {
        key: {
            "id": user_ids[key],
            "role": role_names[key],
            "username": usernames[key],
            "permissions": perms[key],
            "headers": _headers(_token(user_ids[key], usernames[key], role_names[key])),
        }
        for key in user_ids
    }

    data = {
        "engine": migrated_engine,
        "app_engine": app_engine,
        "app_session": app_session,
        "customer_id": customer_id,
        "actors": actors,
        "user_ids": list(user_ids.values()),
    }
    yield data

    app_engine.dispose()
    ids = [str(value) for value in user_ids.values()]
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        process_ids = [
            str(value)
            for value in conn.execute(
                text(
                    """
                    SELECT id FROM eln_processes
                    WHERE created_by IN :ids OR name LIKE 'authz-%'
                    """
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": ids},
            ).scalars()
        ]
        if process_ids:
            _delete_owned(
                conn,
                "DELETE FROM eln_process_steps WHERE process_id IN :ids",
                process_ids,
            )
        _delete_owned(
            conn,
            "DELETE FROM eln_process_steps WHERE created_by IN :ids",
            ids,
        )
        _delete_owned(
            conn,
            "DELETE FROM eln_processes WHERE created_by IN :ids OR name LIKE 'authz-%'",
            ids,
        )
        definition_ids = [
            str(value)
            for value in conn.execute(
                text(
                    """
                    SELECT id FROM eln_process_definitions
                    WHERE created_by IN :ids OR name LIKE 'authz-%'
                    """
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": ids},
            ).scalars()
        ]
        if definition_ids:
            _delete_owned(
                conn,
                """
                DELETE FROM eln_process_definition_steps
                WHERE process_definition_id IN :ids
                """,
                definition_ids,
            )
        _delete_owned(
            conn,
            "DELETE FROM eln_process_definition_steps WHERE created_by IN :ids",
            ids,
        )
        _delete_owned(
            conn,
            """
            DELETE FROM eln_process_definitions
            WHERE created_by IN :ids OR name LIKE 'authz-%'
            """,
            ids,
        )
        _delete_owned(
            conn,
            "DELETE FROM experiment_templates WHERE created_by IN :ids",
            ids,
        )
        _delete_owned(conn, "DELETE FROM users WHERE id IN :ids", ids)
        conn.execute(
            text("DELETE FROM clients WHERE id = :id"),
            {"id": str(customer_id)},
        )


@pytest.fixture
def api(catalog):
    """Each request runs as ``lims_app``, which does not bypass row security."""

    def override_get_db():
        session = catalog["app_session"]()
        session.execute(text("SET ROLE lims_app"))
        from app.core.lab_time import publish_lab_zone

        publish_lab_zone(session)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _actor_lacks_catalog_edit(actor: dict[str, Any]) -> None:
    assert "experiment:manage" in actor["permissions"]
    assert "config:edit" not in actor["permissions"]


def _create_template(api: TestClient, headers: dict[str, str]) -> str:
    response = api.post(
        "/v1/experiment-templates",
        json={
            "name": f"{_PREFIX}-tpl-{uuid.uuid4().hex[:8]}",
            "template_definition": _TEMPLATE_DEF,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _create_definition(api: TestClient, headers: dict[str, str], template_id: str) -> dict[str, Any]:
    name = f"{_PREFIX}-sop-{uuid.uuid4().hex[:8]}"
    response = api.post(
        "/v1/eln-process-definitions",
        json={
            "name": name,
            "description": _DESCRIPTION,
            "steps": [
                {
                    "experiment_template_id": template_id,
                    "step_kind": "eln_experiment",
                    "execution_mode": "eln_experiment",
                    "name": _STEP,
                    "sort_order": 0,
                }
            ],
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["name"] == name
    assert len(body["steps"]) == 1
    return body


@pytest.fixture
def shared_sop(api: TestClient, catalog):
    """A system administrator's procedure, plus a second one the attack must not touch."""
    admin = catalog["actors"]["admin"]["headers"]
    template_id = _create_template(api, admin)
    victim = _create_definition(api, admin, template_id)
    decoy = _create_definition(api, admin, template_id)
    attacker_template = _create_template(api, catalog["actors"]["client_tech"]["headers"])
    return {
        "template_id": template_id,
        "attacker_template": attacker_template,
        "victim": victim,
        "decoy": decoy,
    }


def _assert_unchanged(catalog, victim: dict[str, Any], decoy: dict[str, Any]) -> None:
    stored = _snapshot(catalog["engine"], victim["id"])
    assert stored == {
        "name": victim["name"],
        "description": _DESCRIPTION,
        "active": True,
        "steps": [(_STEP, 0)],
    }
    decoy_stored = _snapshot(catalog["engine"], decoy["id"])
    assert decoy_stored["name"] == decoy["name"]
    assert decoy_stored["steps"] == [(_STEP, 0)]


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
def test_lab_role_can_read_another_clients_definition(api, catalog, shared_sop, actor_key):
    actor = catalog["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    victim = shared_sop["victim"]
    listed = api.get(
        "/v1/eln-process-definitions",
        params={"active": True, "page": 1, "size": 500},
        headers=actor["headers"],
    )
    assert listed.status_code == 200, listed.text
    assert any(row["id"] == victim["id"] for row in listed.json()["definitions"])
    fetched = api.get(
        f"/v1/eln-process-definitions/{victim['id']}",
        headers=actor["headers"],
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["name"] == victim["name"]
    assert fetched.json()["steps"][0]["name"] == _STEP


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
@pytest.mark.parametrize("kind", ["name", "description", "active", "all"])
def test_lab_role_cannot_patch_shared_definition(
    api, catalog, shared_sop, actor_key, kind
):
    actor = catalog["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    victim = shared_sop["victim"]
    token = uuid.uuid4().hex[:8]
    payload = {
        "name": {"name": f"{_PREFIX}-renamed-{token}"},
        "description": {"description": f"Substituted procedure {token}"},
        "active": {"active": False},
        "all": {
            "name": f"{_PREFIX}-renamed-all-{token}",
            "description": f"Substituted procedure {token}",
            "active": False,
        },
    }[kind]
    # The same account cannot edit the analysis catalog.
    analysis = api.patch(
        f"/analyses/{uuid.uuid4()}",
        json={"name": f"{_PREFIX}-analysis"},
        headers=actor["headers"],
    )
    assert analysis.status_code == 403, analysis.text

    response = api.patch(
        f"/v1/eln-process-definitions/{victim['id']}",
        json=payload,
        headers=actor["headers"],
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(catalog, victim, shared_sop["decoy"])


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
def test_lab_role_cannot_add_step_to_shared_definition(
    api, catalog, shared_sop, actor_key
):
    actor = catalog["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    victim = shared_sop["victim"]
    # The caller's own template is visible to them. The missing check is on
    # the definition in the URL, not on the template.
    own_template = _create_template(api, actor["headers"])
    response = api.post(
        f"/v1/eln-process-definitions/{victim['id']}/steps",
        json={
            "experiment_template_id": own_template,
            "step_kind": "eln_experiment",
            "execution_mode": "eln_experiment",
            "name": "Attacker step",
            "sort_order": 1,
        },
        headers=actor["headers"],
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(catalog, victim, shared_sop["decoy"])


def test_later_instance_keeps_the_original_steps(api, catalog, shared_sop):
    """A refused edit must not be what the next run snapshots.

    An instance started before the attempt keeps the copy it already took.
    """
    admin = catalog["actors"]["admin"]["headers"]
    tech = catalog["actors"]["client_tech"]
    _actor_lacks_catalog_edit(tech)
    victim = shared_sop["victim"]
    prior = api.post(
        f"/v1/eln-process-definitions/{victim['id']}/instantiate",
        json={"name": f"{_PREFIX}-prior-{uuid.uuid4().hex[:8]}"},
        headers=admin,
    )
    assert prior.status_code == 201, prior.text
    prior_body = prior.json()
    assert [step["name"] for step in prior_body["steps"]] == [_STEP]

    rename = api.patch(
        f"/v1/eln-process-definitions/{victim['id']}",
        json={"name": f"{_PREFIX}-hijacked-{uuid.uuid4().hex[:8]}", "description": "Hijacked"},
        headers=tech["headers"],
    )
    extra = api.post(
        f"/v1/eln-process-definitions/{victim['id']}/steps",
        json={
            "experiment_template_id": shared_sop["attacker_template"],
            "step_kind": "eln_experiment",
            "execution_mode": "eln_experiment",
            "name": "Attacker step",
            "sort_order": 1,
        },
        headers=tech["headers"],
    )
    stored = _snapshot(catalog["engine"], victim["id"])
    again = api.post(
        f"/v1/eln-process-definitions/{victim['id']}/instantiate",
        json={"name": f"{_PREFIX}-later-{uuid.uuid4().hex[:8]}"},
        headers=admin,
    )
    prior_again = api.get(
        f"/v1/eln-processes/{prior_body['id']}",
        headers=admin,
    )
    problems = []
    if rename.status_code != 403:
        problems.append(f"PATCH returned {rename.status_code}: {rename.text}")
    if extra.status_code != 403:
        problems.append(f"POST step returned {extra.status_code}: {extra.text}")
    if (
        stored["steps"] != [(_STEP, 0)]
        or stored["name"] != victim["name"]
        or stored["description"] != _DESCRIPTION
        or stored["active"] is not True
    ):
        problems.append(f"stored definition is {stored}")
    if again.status_code != 201:
        problems.append(f"later instantiate returned {again.status_code}: {again.text}")
    else:
        later_steps = [step["name"] for step in again.json()["steps"]]
        if later_steps != [_STEP]:
            problems.append(f"later instance steps are {later_steps}")
    if prior_again.status_code != 200:
        problems.append(f"prior instance GET returned {prior_again.status_code}: {prior_again.text}")
    else:
        prior_steps = [step["name"] for step in prior_again.json()["steps"]]
        if prior_steps != [_STEP]:
            problems.append(f"prior instance steps are {prior_steps}")
    assert not problems, "\n".join(problems)


def test_administrator_can_still_update_the_catalog(api, catalog, shared_sop):
    admin = catalog["actors"]["admin"]["headers"]
    victim = shared_sop["victim"]
    renamed = f"{_PREFIX}-admin-edit-{uuid.uuid4().hex[:8]}"
    response = api.patch(
        f"/v1/eln-process-definitions/{victim['id']}",
        json={"description": "Administrator edit"},
        headers=admin,
    )
    assert response.status_code == 200, response.text
    assert response.json()["description"] == "Administrator edit"
    assert response.json()["name"] == victim["name"]
    # Put the description back so later tests in this module see the original row.
    restored = api.patch(
        f"/v1/eln-process-definitions/{victim['id']}",
        json={"description": _DESCRIPTION, "name": renamed},
        headers=admin,
    )
    assert restored.status_code == 200, restored.text
    victim["name"] = renamed
    victim["description"] = _DESCRIPTION


def test_client_role_cannot_read_or_write_definitions(api, catalog, shared_sop, migrated_engine):
    """A Client has neither experiment:manage nor has_experiment_access()."""
    role_id = None
    client_user = uuid.uuid4()
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        role_id = conn.execute(
            text("SELECT id FROM roles WHERE name = 'Client'")
        ).scalar_one()
        conn.execute(
            text(
                """
                INSERT INTO users (
                    id, name, username, email, password_hash, role_id, client_id,
                    active, must_change_password, password_epoch
                )
                VALUES (
                    :id, :name, :username, :email, :locked, :role, :client,
                    true, false, 0
                )
                """
            ),
            {
                "id": str(client_user),
                "name": f"{_PREFIX}-client-{client_user.hex[:8]}",
                "username": f"{_PREFIX}-client-{client_user.hex[:8]}",
                "email": f"{_PREFIX}-client-{client_user.hex[:8]}@example.com",
                "locked": "!seed-locked",
                "role": str(role_id),
                "client": str(catalog["customer_id"]),
            },
        )
    headers = _headers(
        _token(client_user, f"{_PREFIX}-client-{client_user.hex[:8]}", "Client")
    )
    victim = shared_sop["victim"]
    try:
        fetched = api.get(
            f"/v1/eln-process-definitions/{victim['id']}",
            headers=headers,
        )
        patched = api.patch(
            f"/v1/eln-process-definitions/{victim['id']}",
            json={"name": f"{_PREFIX}-client-rename"},
            headers=headers,
        )
        assert fetched.status_code == 403, fetched.text
        assert patched.status_code == 403, patched.text
        _assert_unchanged(catalog, victim, shared_sop["decoy"])
    finally:
        with migrated_engine.begin() as conn:
            conn.execute(text("RESET ROLE"))
            conn.execute(
                text("DELETE FROM users WHERE id = :id"),
                {"id": str(client_user)},
            )
