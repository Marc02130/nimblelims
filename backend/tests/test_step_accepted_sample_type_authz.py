"""Step accepted-sample-type writes are part of the shared procedure catalog.

``PUT /v1/eln-process-definitions/{definition_id}/steps/{step_id}/accepted-sample-types``
requires only ``experiment:manage``. Lab Technician and Lab Manager hold that
permission and do not hold ``config:edit``. Migration 0124 lets every lab role
insert, update, and delete
``eln_process_definition_step_accepted_sample_types``. Replacing the list on
the first typed step also deletes and inserts ``routing_map`` rows for that
procedure (``RoutingService.replace_step_accepted_types``).

These tests fail while a lab role can change another client's allow-list or
the routing rows derived from it. They pass when that caller is refused, the
stored allow-list and routing rows are unchanged, and a caller who holds both
``experiment:manage`` and ``config:edit`` can still replace the list on the
definition named in the URL. Direct inserts, updates, and deletes under the
lab-role database session are refused, and a configuration editor (``config:edit``
without a lab role) can still write the table.

Reads stay open to lab roles. ``POST /v1/routing-map`` stays limited to
``config:edit``.

Not asserted here:
- The Client role. It does not hold ``experiment:manage``, so the existing
  permission dependency already refuses the route.
- An empty allow-list. The swap below is the same replace function and already
  deletes the previous rows and inserts the caller's rows.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, create_engine, event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import create_access_token
from app.database import get_db
from app.main import app
from db.append_only_tables import APPEND_ONLY_REVOKES
from tests.conftest import reset_migrated_engine_sessions

_PREFIX = "stype-authz"
_FIRST_STEP = "Asked-for assay"
_LATER_STEP = "Later assay"
_SAMPLE_LIST = "55555555-5555-5555-5555-555555555555"
_CONFIG_EDITOR_ROLE = "abababab-abab-abab-abab-abababababab"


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


def _grant_lims_app(conn) -> None:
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
            conn.execute(text(f"REVOKE {privilege} ON TABLE {table} FROM lims_app"))


def _sample_type_id(conn, name: str) -> str:
    return conn.execute(
        text(
            """
            SELECT id::text
            FROM list_entries
            WHERE list_id = :list_id AND name = :name
            """
        ),
        {"list_id": _SAMPLE_LIST, "name": name},
    ).scalar_one()


def _catalog_state(engine, definition_id: str) -> dict[str, Any]:
    """Allow-list and routing rows for one definition, read past RLS."""
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        steps = conn.execute(
            text(
                """
                SELECT s.sort_order, s.name,
                       COALESCE(array_agg(a.sample_type_id::text ORDER BY a.sample_type_id)
                           FILTER (WHERE a.sample_type_id IS NOT NULL), ARRAY[]::text[])
                FROM eln_process_definition_steps s
                LEFT JOIN eln_process_definition_step_accepted_sample_types a
                  ON a.step_id = s.id
                WHERE s.process_definition_id = CAST(:id AS uuid)
                GROUP BY s.sort_order, s.name
                ORDER BY s.sort_order, s.name
                """
            ),
            {"id": definition_id},
        ).fetchall()
        routes = conn.execute(
            text(
                """
                SELECT sample_type_id::text, active, tat_range::text
                FROM routing_map
                WHERE CAST(:id AS uuid) = ANY(process_definition_ids)
                ORDER BY sample_type_id::text, tat_range::text
                """
            ),
            {"id": definition_id},
        ).fetchall()
    return {
        "steps": [
            (row[0], row[1], tuple(row[2]))
            for row in steps
        ],
        "routes": [(row[0], row[1], row[2]) for row in routes],
    }


def _assert_unchanged(engine, victim_id: str, decoy_id: str, before: dict, decoy_before: dict) -> None:
    assert _catalog_state(engine, victim_id) == before
    assert _catalog_state(engine, decoy_id) == decoy_before


@pytest.fixture(scope="module")
def world(migrated_engine):
    """Lab roles that run work, plus an administrator and a configuration editor."""
    reset_migrated_engine_sessions(migrated_engine)
    customer_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    client_tech_id = uuid.uuid4()
    client_manager_id = uuid.uuid4()
    system_tech_id = uuid.uuid4()
    editor_id = uuid.uuid4()
    user_ids = {
        "admin": admin_id,
        "client_tech": client_tech_id,
        "client_manager": client_manager_id,
        "system_tech": system_tech_id,
        "editor": editor_id,
    }
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        _grant_lims_app(conn)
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
        roles = {
            name: conn.execute(
                text("SELECT id FROM roles WHERE name = :name"),
                {"name": name},
            ).scalar_one()
            for name in (
                "Administrator",
                "Lab Manager",
                "Lab Technician",
                "Configuration Editor",
            )
        }
        assert str(roles["Configuration Editor"]) == _CONFIG_EDITOR_ROLE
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
                ("editor", "Configuration Editor"),
            )
        }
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
                     :tech_role, :system_client, true, false, 0),
                    (:editor, :editor_name, :editor_user, :editor_email, :locked,
                     :editor_role, :system_client, true, false, 0)
                """
            ),
            {
                "locked": "!seed-locked",
                "system_client": str(SYSTEM_CLIENT_ID),
                "customer": str(customer_id),
                "admin_role": str(roles["Administrator"]),
                "tech_role": str(roles["Lab Technician"]),
                "mgr_role": str(roles["Lab Manager"]),
                "editor_role": str(roles["Configuration Editor"]),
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
                "editor": str(editor_id),
                "editor_name": f"{_PREFIX}-editor-{editor_id.hex[:8]}",
                "editor_user": f"{_PREFIX}-editor-{editor_id.hex[:8]}",
                "editor_email": f"{_PREFIX}-editor-{editor_id.hex[:8]}@example.com",
            },
        )
        configured = _sample_type_id(conn, "Blood")
        substituted = _sample_type_id(conn, "Urine")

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
        "editor": f"{_PREFIX}-editor-{editor_id.hex[:8]}",
    }
    role_names = {
        "admin": "Administrator",
        "client_tech": "Lab Technician",
        "client_manager": "Lab Manager",
        "system_tech": "Lab Technician",
        "editor": "Configuration Editor",
    }
    client_ids = {
        "admin": SYSTEM_CLIENT_ID,
        "client_tech": customer_id,
        "client_manager": customer_id,
        "system_tech": SYSTEM_CLIENT_ID,
        "editor": SYSTEM_CLIENT_ID,
    }
    actors = {
        key: {
            "id": user_ids[key],
            "role": role_names[key],
            "username": usernames[key],
            "permissions": perms[key],
            "client_id": client_ids[key],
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
        "configured_type": configured,
        "substituted_type": substituted,
    }
    yield data

    app_engine.dispose()
    ids = [str(value) for value in user_ids.values()]
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        _delete_owned(
            conn,
            """
            DELETE FROM routing_map
            WHERE created_by IN :ids OR modified_by IN :ids
            """,
            ids,
        )
        definition_ids = [
            str(value)
            for value in conn.execute(
                text(
                    """
                    SELECT id FROM eln_process_definitions
                    WHERE created_by IN :ids OR name LIKE 'stype-authz-%'
                    """
                ).bindparams(bindparam("ids", expanding=True)),
                {"ids": ids},
            ).scalars()
        ]
        if definition_ids:
            _delete_owned(
                conn,
                """
                DELETE FROM eln_process_definition_step_accepted_sample_types
                WHERE step_id IN (
                    SELECT id FROM eln_process_definition_steps
                    WHERE process_definition_id IN :ids
                )
                """,
                definition_ids,
            )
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
            """
            DELETE FROM eln_process_definitions
            WHERE created_by IN :ids OR name LIKE 'stype-authz-%'
            """,
            ids,
        )
        _delete_owned(
            conn,
            "DELETE FROM analyses WHERE created_by IN :ids OR name LIKE 'stype-authz-%'",
            ids,
        )
        _delete_owned(conn, "DELETE FROM users WHERE id IN :ids", ids)
        conn.execute(
            text("DELETE FROM clients WHERE id = :id"),
            {"id": str(customer_id)},
        )


def _delete_owned(conn, sql: str, ids: list[str]) -> None:
    statement = text(sql).bindparams(bindparam("ids", expanding=True))
    conn.execute(statement, {"ids": ids})


@pytest.fixture
def api(world):
    """Each request runs as ``lims_app``, which does not bypass row security."""

    def override_get_db():
        session = world["app_session"]()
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


def _create_analysis(api: TestClient, headers: dict[str, str]) -> str:
    response = api.post(
        "/analyses",
        json={
            "name": f"{_PREFIX}-method-{uuid.uuid4().hex[:8]}",
            "method": "plate",
            "description": "Shared assay",
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _create_definition(
    api: TestClient,
    headers: dict[str, str],
    analysis_id: str,
    *,
    later_analysis_id: str | None = None,
) -> dict[str, Any]:
    steps = [
        {
            "analysis_id": analysis_id,
            "step_kind": "lims_run",
            "execution_mode": "lims_run",
            "name": _FIRST_STEP,
            "sort_order": 0,
        }
    ]
    if later_analysis_id is not None:
        steps.append(
            {
                "analysis_id": later_analysis_id,
                "step_kind": "lims_run",
                "execution_mode": "lims_run",
                "name": _LATER_STEP,
                "sort_order": 1,
            }
        )
    response = api.post(
        "/v1/eln-process-definitions",
        json={
            "name": f"{_PREFIX}-sop-{uuid.uuid4().hex[:8]}",
            "description": "Shared procedure",
            "steps": steps,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _put_types(
    api: TestClient,
    headers: dict[str, str],
    definition_id: str,
    step_id: str,
    sample_type_ids: list[str],
):
    return api.put(
        f"/v1/eln-process-definitions/{definition_id}/steps/{step_id}/accepted-sample-types",
        json={"sample_type_ids": sample_type_ids},
        headers=headers,
    )


def _step_id(definition: dict[str, Any], name: str) -> str:
    matches = [step["id"] for step in definition["steps"] if step["name"] == name]
    assert matches, definition["steps"]
    return matches[0]


@pytest.fixture
def shared_route(api: TestClient, world):
    """Administrator's procedure, its route, and a second procedure left alone."""
    admin = world["actors"]["admin"]["headers"]
    configured = world["configured_type"]
    analysis_id = _create_analysis(api, admin)
    later_analysis_id = _create_analysis(api, admin)
    decoy_analysis_id = _create_analysis(api, admin)
    victim = _create_definition(
        api, admin, analysis_id, later_analysis_id=later_analysis_id
    )
    decoy = _create_definition(api, admin, decoy_analysis_id)
    for definition, names in (
        (victim, (_FIRST_STEP, _LATER_STEP)),
        (decoy, (_FIRST_STEP,)),
    ):
        for name in names:
            saved = _put_types(
                api,
                admin,
                definition["id"],
                _step_id(definition, name),
                [configured],
            )
            assert saved.status_code == 200, saved.text
            assert saved.json()["sample_type_ids"] == [configured]
    for definition, step_name in ((victim, _FIRST_STEP), (decoy, _FIRST_STEP)):
        created = api.post(
            "/v1/routing-map",
            json={
                "asked_for_step_id": _step_id(definition, step_name),
                "tat_min": 1,
                "tat_max": 5,
                "process_definition_ids": [definition["id"]],
                "active": True,
            },
            headers=admin,
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert len(body) == 1
        assert body[0]["sample_type_id"] == configured
        assert body[0]["process_definition_ids"] == [definition["id"]]
    before = _catalog_state(world["engine"], victim["id"])
    decoy_before = _catalog_state(world["engine"], decoy["id"])
    assert before["routes"]
    assert decoy_before["routes"]
    return {
        "victim": victim,
        "decoy": decoy,
        "before": before,
        "decoy_before": decoy_before,
        "analysis_id": analysis_id,
    }


def _substituted_body(world) -> list[str]:
    return [world["substituted_type"]]


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
def test_lab_role_cannot_replace_shared_allow_list_or_routing(
    api, world, shared_route, actor_key
):
    actor = world["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    victim = shared_route["victim"]
    decoy = shared_route["decoy"]
    first_id = _step_id(victim, _FIRST_STEP)

    routing = api.post(
        "/v1/routing-map",
        json={
            "asked_for_step_id": first_id,
            "tat_min": 2,
            "tat_max": 6,
            "process_definition_ids": [victim["id"]],
            "active": True,
        },
        headers=actor["headers"],
    )
    assert routing.status_code == 403, routing.text

    renamed = api.patch(
        f"/v1/eln-process-definitions/{victim['id']}",
        json={"name": f"{_PREFIX}-renamed-{uuid.uuid4().hex[:8]}"},
        headers=actor["headers"],
    )
    assert renamed.status_code == 403, renamed.text

    response = _put_types(
        api,
        actor["headers"],
        victim["id"],
        first_id,
        _substituted_body(world),
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(
        world["engine"],
        victim["id"],
        decoy["id"],
        shared_route["before"],
        shared_route["decoy_before"],
    )


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
def test_lab_role_cannot_replace_later_step_allow_list(
    api, world, shared_route, actor_key
):
    actor = world["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    victim = shared_route["victim"]
    response = _put_types(
        api,
        actor["headers"],
        victim["id"],
        _step_id(victim, _LATER_STEP),
        _substituted_body(world),
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(
        world["engine"],
        victim["id"],
        shared_route["decoy"]["id"],
        shared_route["before"],
        shared_route["decoy_before"],
    )


def test_replace_refuses_a_step_from_a_different_definition(api, world, shared_route):
    """The step that is written is the step on the definition that was authorized."""
    actor = world["actors"]["client_tech"]
    _actor_lacks_catalog_edit(actor)
    victim = shared_route["victim"]
    decoy = shared_route["decoy"]
    response = _put_types(
        api,
        actor["headers"],
        decoy["id"],
        _step_id(victim, _FIRST_STEP),
        _substituted_body(world),
    )
    assert response.status_code == 404, response.text
    _assert_unchanged(
        world["engine"],
        victim["id"],
        decoy["id"],
        shared_route["before"],
        shared_route["decoy_before"],
    )


def test_catalog_editor_replace_updates_only_the_named_definition(api, world, shared_route):
    admin = world["actors"]["admin"]
    assert "config:edit" in admin["permissions"]
    assert "experiment:manage" in admin["permissions"]
    victim = shared_route["victim"]
    decoy = shared_route["decoy"]
    substituted = world["substituted_type"]
    response = _put_types(
        api,
        admin["headers"],
        victim["id"],
        _step_id(victim, _FIRST_STEP),
        [substituted],
    )
    assert response.status_code == 200, response.text
    assert response.json()["sample_type_ids"] == [substituted]
    stored = _catalog_state(world["engine"], victim["id"])
    first = [step for step in stored["steps"] if step[1] == _FIRST_STEP][0]
    later = [step for step in stored["steps"] if step[1] == _LATER_STEP][0]
    assert first[2] == (substituted,)
    assert later[2] == (world["configured_type"],)
    assert stored["routes"] == [(substituted, True, "[1,6)")]
    assert _catalog_state(world["engine"], decoy["id"]) == shared_route["decoy_before"]


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
def test_lab_role_cannot_replace_allow_list_on_its_own_definition(
    api, world, shared_route, actor_key
):
    actor = world["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    own = _create_definition(api, actor["headers"], shared_route["analysis_id"])
    response = _put_types(
        api,
        actor["headers"],
        own["id"],
        _step_id(own, _FIRST_STEP),
        _substituted_body(world),
    )
    assert response.status_code == 403, response.text
    stored = _catalog_state(world["engine"], own["id"])
    assert stored["steps"][0][2] == ()
    assert stored["routes"] == []


def _as_lims_app(engine, user_id, client_id):
    connection = engine.connect()
    transaction = connection.begin()
    connection.execute(text("SET ROLE lims_app"))
    connection.execute(
        text("SELECT set_config('app.current_user_id', :v, true)"),
        {"v": str(user_id)},
    )
    connection.execute(
        text("SELECT set_config('app.client_id', :v, true)"),
        {"v": str(client_id)},
    )
    flags = connection.execute(
        text(
            """
            SELECT current_user, rolsuper, rolbypassrls
            FROM pg_roles
            WHERE rolname = current_user
            """
        )
    ).one()
    assert tuple(flags) == ("lims_app", False, False)
    return connection, transaction


def _write(engine, actor, sql: str, params: dict) -> tuple[str, Any]:
    connection, transaction = _as_lims_app(engine, actor["id"], actor["client_id"])
    try:
        try:
            result = connection.execute(text(sql), params)
        except DBAPIError as exc:
            return ("denied", str(exc.orig))
        return ("ok", result.rowcount)
    finally:
        transaction.rollback()
        connection.close()


def _allow_list_params(world, shared_route) -> dict[str, str]:
    victim = shared_route["victim"]
    return {
        "step_id": _step_id(victim, _FIRST_STEP),
        "sample_type_id": world["substituted_type"],
        "row_id": str(uuid.uuid4()),
    }


_INSERT = """
INSERT INTO eln_process_definition_step_accepted_sample_types
    (id, step_id, sample_type_id)
VALUES (CAST(:row_id AS uuid), CAST(:step_id AS uuid), CAST(:sample_type_id AS uuid))
"""

_UPDATE = """
UPDATE eln_process_definition_step_accepted_sample_types
SET sample_type_id = CAST(:sample_type_id AS uuid)
WHERE step_id = CAST(:step_id AS uuid)
"""

_DELETE = """
DELETE FROM eln_process_definition_step_accepted_sample_types
WHERE step_id = CAST(:step_id AS uuid)
"""


def _assert_write_refused(outcome: tuple[str, Any]) -> None:
    status, detail = outcome
    if status == "denied":
        assert "row-level security" in detail.lower()
        return
    assert detail == 0


@pytest.mark.parametrize(
    "actor_key",
    ["client_tech", "client_manager", "system_tech"],
)
@pytest.mark.parametrize(
    "statement",
    [_INSERT, _UPDATE, _DELETE],
    ids=["insert", "update", "delete"],
)
def test_lab_role_database_session_cannot_write_allow_list(
    world, shared_route, actor_key, statement
):
    actor = world["actors"][actor_key]
    _actor_lacks_catalog_edit(actor)
    outcome = _write(
        world["engine"], actor, statement, _allow_list_params(world, shared_route)
    )
    _assert_write_refused(outcome)
    _assert_unchanged(
        world["engine"],
        shared_route["victim"]["id"],
        shared_route["decoy"]["id"],
        shared_route["before"],
        shared_route["decoy_before"],
    )


def test_lab_role_can_still_read_allow_list(world, shared_route):
    actor = world["actors"]["client_tech"]
    connection, transaction = _as_lims_app(
        world["engine"], actor["id"], actor["client_id"]
    )
    try:
        rows = connection.execute(
            text(
                """
                SELECT sample_type_id::text
                FROM eln_process_definition_step_accepted_sample_types
                WHERE step_id = CAST(:step_id AS uuid)
                """
            ),
            {"step_id": _step_id(shared_route["victim"], _FIRST_STEP)},
        ).fetchall()
    finally:
        transaction.rollback()
        connection.close()
    assert [row[0] for row in rows] == [world["configured_type"]]


def test_config_editor_database_session_can_write_allow_list(world, shared_route):
    editor = world["actors"]["editor"]
    assert "config:edit" in editor["permissions"]
    assert "experiment:manage" not in editor["permissions"]
    outcome = _write(
        world["engine"], editor, _INSERT, _allow_list_params(world, shared_route)
    )
    assert outcome == ("ok", 1)
    _assert_unchanged(
        world["engine"],
        shared_route["victim"]["id"],
        shared_route["decoy"]["id"],
        shared_route["before"],
        shared_route["decoy_before"],
    )
