"""Client accounts must not read the lab routing map.

GET /v1/routing-map and GET step accepted-sample-types currently depend
only on a signed-in user. routing_map and
eln_process_definition_step_accepted_sample_types allow a row when
is_admin() is true or current_user_id() is not null, and
current_user_id() substitutes a nil id when the session setting is
missing. These tests fail while that is true.

A lab technician who runs work must still be able to read the same rows.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import NumericRange
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.security import create_access_token, get_password_hash
from app.database import get_db
from app.main import app
from models.analysis import Analysis
from models.client import Client
from models.entry import ELNProcessDefinition, ELNProcessDefinitionStep
from models.lab_setting import LAB_SETTINGS_ID, LabSetting
from models.list import List, ListEntry
from models.user import Permission, Role, User, role_permissions
from models.work_order import RoutingMap, StepAcceptedSampleType

# Obvious placeholder. The tests sign in with a bearer token, not this value.
_PASSWORD_PLACEHOLDER = "placeholder"

_TAT_MIN = 4
_TAT_MAX = 9

_CLIENT_ROLE_ID = "dddddddd-dddd-dddd-dddd-dddddddddddd"
_TECH_ROLE_ID = "cccccccc-cccc-cccc-cccc-cccccccccccc"
_EDITOR_ROLE_ID = "abababab-abab-abab-abab-abababababab"
_ADMIN_USER_ID = "00000000-0000-0000-0000-000000000001"


def _token(user: User, role_name: str) -> str:
    return create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": [],
        }
    )


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _grant_lims_app(connection) -> None:
    """Match the grants start.sh applies via ensure_lims_app_role."""
    connection.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
    connection.execute(
        text(
            "GRANT SELECT, INSERT, UPDATE, DELETE "
            "ON ALL TABLES IN SCHEMA public TO lims_app"
        )
    )
    connection.execute(
        text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app")
    )


def _assert_lims_app(connection) -> None:
    row = connection.execute(
        text(
            "SELECT current_user, rolsuper, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user"
        )
    ).one()
    assert row[0] == "lims_app"
    assert row[1] is False
    assert row[2] is False


@pytest.fixture
def routing_world(migrated_engine):
    """One lab route, read through lims_app the way the API does."""
    connection = migrated_engine.connect()
    transaction = connection.begin()
    connection.execute(text("RESET ROLE"))
    _grant_lims_app(connection)
    Session = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=connection,
        join_transaction_mode="create_savepoint",
    )
    session = Session()
    suffix = uuid4().hex[:8]
    zone = session.get(LabSetting, LAB_SETTINGS_ID)
    if zone is None:
        session.add(LabSetting(id=LAB_SETTINGS_ID, timezone="UTC"))
    else:
        zone.timezone = "UTC"

    customer = Client(name=f"Customer {suffix}", description="Portal tenant")
    session.add(customer)
    session.flush()

    client_role = session.get(Role, _CLIENT_ROLE_ID)
    tech_role = session.get(Role, _TECH_ROLE_ID)
    editor_role = session.get(Role, _EDITOR_ROLE_ID)
    assert client_role is not None and client_role.name == "Client"
    assert tech_role is not None and tech_role.name == "Lab Technician"
    assert editor_role is not None and editor_role.name == "Configuration Editor"

    sample_read = (
        session.query(Permission).filter(Permission.name == "sample:read").one()
    )
    portal_role = Role(
        name=f"PortalReader-{suffix}",
        description="Signed-in reader with no lab role",
    )
    session.add(portal_role)
    session.flush()
    session.execute(
        role_permissions.insert().values(
            role_id=portal_role.id, permission_id=sample_read.id
        )
    )

    def _user(username: str, role: Role) -> User:
        user = User(
            name=username,
            username=username,
            email=f"{username}@example.com",
            password_hash=get_password_hash(_PASSWORD_PLACEHOLDER),
            role_id=role.id,
            client_id=customer.id,
            active=True,
            must_change_password=False,
            password_epoch=0,
        )
        session.add(user)
        session.flush()
        return user

    client_user = _user(f"routing-client-{suffix}", client_role)
    portal_user = _user(f"routing-reader-{suffix}", portal_role)
    tech_user = _user(f"routing-tech-{suffix}", tech_role)
    editor_user = _user(f"routing-editor-{suffix}", editor_role)

    sample_list = List(name=f"Route types {suffix}", description="Sample types")
    session.add(sample_list)
    session.flush()
    sample_type = ListEntry(
        list_id=sample_list.id,
        name=f"Plasma-{suffix}",
        description="Inbound type",
    )
    analysis = Analysis(
        name=f"Customer method {suffix}",
        description="Lab assay",
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    session.add_all([sample_type, analysis])
    session.flush()

    definition = ELNProcessDefinition(
        name=f"Internal route {suffix}",
        description="Lab process chain",
        active=True,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    session.add(definition)
    session.flush()
    step = ELNProcessDefinitionStep(
        process_definition_id=definition.id,
        step_kind="lims_run",
        execution_mode="lims_run",
        analysis_id=analysis.id,
        name="Asked-for assay",
        sort_order=0,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    session.add(step)
    session.flush()
    accepted = StepAcceptedSampleType(
        step_id=step.id, sample_type_id=sample_type.id
    )
    route = RoutingMap(
        analysis_id=analysis.id,
        asked_for_step_id=step.id,
        sample_type_id=sample_type.id,
        tat_range=NumericRange(_TAT_MIN, _TAT_MAX, "[]"),
        process_definition_ids=[definition.id],
        active=True,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    session.add_all([accepted, route])
    session.flush()

    session.connection().execute(text("SET ROLE lims_app"))
    _assert_lims_app(connection)

    def override_get_db():
        from app.core.lab_time import publish_lab_zone

        publish_lab_zone(session)
        yield session

    app.dependency_overrides[get_db] = override_get_db
    test_client = TestClient(app)
    test_client.__enter__()

    world = {
        "connection": connection,
        "session": session,
        "http": test_client,
        "client_token": _token(client_user, "Client"),
        "portal_token": _token(portal_user, portal_role.name),
        "tech_token": _token(tech_user, "Lab Technician"),
        "editor_token": _token(editor_user, "Configuration Editor"),
        "client_user_id": client_user.id,
        "portal_user_id": portal_user.id,
        "tech_user_id": tech_user.id,
        "editor_user_id": editor_user.id,
        "admin_user_id": _ADMIN_USER_ID,
        "map_id": route.id,
        "analysis_id": analysis.id,
        "step_id": step.id,
        "definition_id": definition.id,
        "sample_type_id": sample_type.id,
    }
    try:
        yield world
    finally:
        test_client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        session.close()
        connection.execute(text("RESET ROLE"))
        transaction.rollback()
        connection.close()


def _routing_ids(world) -> tuple[str, str, str]:
    return (
        str(world["definition_id"]),
        str(world["analysis_id"]),
        str(world["step_id"]),
    )


def _assert_route_hidden(response, world) -> None:
    definition_id, analysis_id, step_id = _routing_ids(world)
    assert response.status_code == 403, response.text
    body = response.text
    assert definition_id not in body
    assert analysis_id not in body
    assert step_id not in body
    assert str(world["sample_type_id"]) not in body


def _visible_route(response, world) -> dict:
    assert response.status_code == 200, response.text
    definition_id, analysis_id, step_id = _routing_ids(world)
    matches = [
        row
        for row in response.json()
        if definition_id in (row.get("process_definition_ids") or [])
    ]
    assert len(matches) == 1, response.text
    row = matches[0]
    assert row["analysis_id"] == analysis_id
    assert row["asked_for_step_id"] == step_id
    assert row["tat_min"] == _TAT_MIN
    assert row["tat_max"] == _TAT_MAX
    assert row["sample_type_id"] == str(world["sample_type_id"])
    return row


def _count_map(connection, map_id) -> int:
    return connection.execute(
        text("SELECT count(*) FROM routing_map WHERE id = :id"),
        {"id": map_id},
    ).scalar()


def _set_user(connection, user_id) -> None:
    connection.execute(
        text("SELECT set_config('app.current_user_id', :u, true)"),
        {"u": "" if user_id is None else str(user_id)},
    )


def test_client_role_cannot_read_routing_map(routing_world):
    response = routing_world["http"].get(
        "/v1/routing-map",
        headers=_auth(routing_world["client_token"]),
    )
    _assert_route_hidden(response, routing_world)


def test_client_role_cannot_read_filtered_routing_map(routing_world):
    """A query string is not an authorization check."""
    analysis_id = routing_world["analysis_id"]
    response = routing_world["http"].get(
        "/v1/routing-map",
        params={
            "analysis_id": str(analysis_id),
            "sample_type_id": str(routing_world["sample_type_id"]),
            "active_only": False,
        },
        headers=_auth(routing_world["client_token"]),
    )
    assert response.status_code == 403, response.text
    body = response.text
    assert str(routing_world["definition_id"]) not in body
    assert str(routing_world["step_id"]) not in body


def test_signed_in_non_lab_reader_cannot_read_routing_map(routing_world):
    response = routing_world["http"].get(
        "/v1/routing-map",
        headers=_auth(routing_world["portal_token"]),
    )
    _assert_route_hidden(response, routing_world)


def test_client_role_cannot_read_step_accepted_sample_types(routing_world):
    definition_id = routing_world["definition_id"]
    step_id = routing_world["step_id"]
    response = routing_world["http"].get(
        f"/v1/eln-process-definitions/{definition_id}/steps/{step_id}/accepted-sample-types",
        headers=_auth(routing_world["client_token"]),
    )
    assert response.status_code == 403, response.text
    assert str(routing_world["sample_type_id"]) not in response.text
    assert str(step_id) not in response.text


def test_lab_technician_can_read_routing_map(routing_world):
    response = routing_world["http"].get(
        "/v1/routing-map",
        headers=_auth(routing_world["tech_token"]),
    )
    _visible_route(response, routing_world)


def test_lab_technician_can_read_filtered_routing_map(routing_world):
    response = routing_world["http"].get(
        "/v1/routing-map",
        params={"analysis_id": str(routing_world["analysis_id"]), "active_only": False},
        headers=_auth(routing_world["tech_token"]),
    )
    _visible_route(response, routing_world)


def test_configuration_editor_can_read_routing_map(routing_world):
    response = routing_world["http"].get(
        "/v1/routing-map",
        headers=_auth(routing_world["editor_token"]),
    )
    _visible_route(response, routing_world)


def test_lims_app_configuration_editor_can_select_routing_map(routing_world):
    connection = routing_world["connection"]
    _set_user(connection, routing_world["editor_user_id"])
    assert _count_map(connection, routing_world["map_id"]) == 1


def test_lab_technician_can_read_step_accepted_sample_types(routing_world):
    definition_id = routing_world["definition_id"]
    step_id = routing_world["step_id"]
    response = routing_world["http"].get(
        f"/v1/eln-process-definitions/{definition_id}/steps/{step_id}/accepted-sample-types",
        headers=_auth(routing_world["tech_token"]),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert str(routing_world["sample_type_id"]) in [str(item) for item in body["sample_type_ids"]]


def test_anonymous_routing_map_is_unauthorized(routing_world):
    response = routing_world["http"].get("/v1/routing-map")
    assert response.status_code == 401, response.text
    assert str(routing_world["definition_id"]) not in response.text


def test_lims_app_client_session_cannot_select_routing_map(routing_world):
    connection = routing_world["connection"]
    _assert_lims_app(connection)
    _set_user(connection, routing_world["client_user_id"])
    assert _count_map(connection, routing_world["map_id"]) == 0


def test_lims_app_non_lab_reader_cannot_select_routing_map(routing_world):
    connection = routing_world["connection"]
    _set_user(connection, routing_world["portal_user_id"])
    assert _count_map(connection, routing_world["map_id"]) == 0


def test_lims_app_blank_user_cannot_select_routing_map(routing_world):
    """A missing session setting must not count as a user."""
    connection = routing_world["connection"]
    _assert_lims_app(connection)
    _set_user(connection, None)
    assert _count_map(connection, routing_world["map_id"]) == 0
    accepted = connection.execute(
        text(
            "SELECT count(*) FROM eln_process_definition_step_accepted_sample_types "
            "WHERE step_id = :step_id"
        ),
        {"step_id": routing_world["step_id"]},
    ).scalar()
    assert accepted == 0


def test_lims_app_client_cannot_select_step_accepted_types(routing_world):
    connection = routing_world["connection"]
    _set_user(connection, routing_world["client_user_id"])
    accepted = connection.execute(
        text(
            "SELECT count(*) FROM eln_process_definition_step_accepted_sample_types "
            "WHERE step_id = :step_id"
        ),
        {"step_id": routing_world["step_id"]},
    ).scalar()
    assert accepted == 0


def test_lims_app_lab_technician_can_select_routing_map(routing_world):
    connection = routing_world["connection"]
    _set_user(connection, routing_world["tech_user_id"])
    assert _count_map(connection, routing_world["map_id"]) == 1
    row = connection.execute(
        text(
            "SELECT analysis_id, asked_for_step_id, process_definition_ids "
            "FROM routing_map WHERE id = :id"
        ),
        {"id": routing_world["map_id"]},
    ).one()
    assert row[0] == routing_world["analysis_id"]
    assert row[1] == routing_world["step_id"]
    assert routing_world["definition_id"] in list(row[2])


def test_lims_app_admin_can_select_routing_map(routing_world):
    connection = routing_world["connection"]
    _set_user(connection, routing_world["admin_user_id"])
    assert _count_map(connection, routing_world["map_id"]) == 1
