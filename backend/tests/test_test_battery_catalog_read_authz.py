"""Portal accounts must not learn the lab test-battery menu.

GET /test-batteries, GET /test-batteries/{id}, and
GET /test-batteries/{id}/analyses currently depend only on a signed-in
user. Each response includes the battery description, and the detail and
analyses responses include every analysis name and its method. These tests
fail while that is true.

A configuration editor, who holds the permission used for battery writes,
must still be able to read the battery that was requested, including its
method. A caller who is allowed to read one battery must not receive
another battery's method on that read.
"""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.security import create_access_token, get_password_hash
from app.database import get_db
from app.main import app
from models.analysis import Analysis
from models.client import Client
from models.lab_setting import LAB_SETTINGS_ID, LabSetting
from models.test_battery import BatteryAnalysis, TestBattery
from models.user import Permission, Role, User, role_permissions

# Obvious placeholder. The tests sign in with a bearer token, not this value.
_PASSWORD_PLACEHOLDER = "placeholder"

_CLIENT_ROLE_ID = "dddddddd-dddd-dddd-dddd-dddddddddddd"
_EDITOR_ROLE_ID = "abababab-abab-abab-abab-abababababab"
_ADMIN_USER_ID = "00000000-0000-0000-0000-000000000001"

_DENIED = {403, 404}


def _token(user: User, role_name: str) -> str:
    return create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": [],
            "pwd_epoch": 0,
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


def _secrets(world) -> tuple[str, ...]:
    return (
        world["desc_a"],
        world["desc_b"],
        world["assay_a"],
        world["assay_b"],
        world["method_a"],
        world["method_b"],
        str(world["analysis_a"]),
        str(world["analysis_b"]),
    )


def _assert_menu_hidden(response, world) -> None:
    """Denied, or a body that does not carry the menu, the grouping, or methods."""
    body = response.text
    for secret in _secrets(world):
        assert secret not in body, body
    if response.status_code == 200:
        return
    assert response.status_code in _DENIED, body


def _assert_requested_composition(response, world, *, include_description: bool) -> None:
    """The authorized read is battery A, not battery B."""
    assert response.status_code == 200, response.text
    body = response.text
    assert world["method_a"] in body
    assert world["assay_a"] in body
    assert str(world["analysis_a"]) in body
    assert world["method_b"] not in body
    assert world["assay_b"] not in body
    assert str(world["analysis_b"]) not in body
    assert world["desc_b"] not in body
    if include_description:
        assert world["desc_a"] in body


@pytest.fixture
def battery_world(migrated_engine):
    """Two batteries, read through lims_app the way the API does."""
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

    customer = Client(name=f"Portal customer {suffix}", description="Portal tenant")
    session.add(customer)
    session.flush()

    client_role = session.get(Role, _CLIENT_ROLE_ID)
    editor_role = session.get(Role, _EDITOR_ROLE_ID)
    assert client_role is not None and client_role.name == "Client"
    assert editor_role is not None and editor_role.name == "Configuration Editor"

    sample_read = (
        session.query(Permission).filter(Permission.name == "sample:read").one()
    )
    portal_role = Role(
        name=f"PortalReader-{suffix}",
        description="Signed-in reader with no catalog permission",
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

    client_user = _user(f"battery-client-{suffix}", client_role)
    portal_user = _user(f"battery-reader-{suffix}", portal_role)
    editor_user = _user(f"battery-editor-{suffix}", editor_role)

    method_a = f"ProprietaryMethodA{suffix}"
    method_b = f"ProprietaryMethodB{suffix}"
    assay_a = f"AssaySoldTogetherA{suffix}"
    assay_b = f"AssaySoldTogetherB{suffix}"
    desc_a = f"BundleDescriptionA{suffix}"
    desc_b = f"BundleDescriptionB{suffix}"
    analysis_a = Analysis(
        name=assay_a,
        description="Internal assay",
        method=method_a,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    analysis_b = Analysis(
        name=assay_b,
        description="Other internal assay",
        method=method_b,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    session.add_all([analysis_a, analysis_b])
    session.flush()

    battery_a = TestBattery(
        name=f"PanelA{suffix}",
        description=desc_a,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    battery_b = TestBattery(
        name=f"PanelB{suffix}",
        description=desc_b,
        created_by=_ADMIN_USER_ID,
        modified_by=_ADMIN_USER_ID,
    )
    session.add_all([battery_a, battery_b])
    session.flush()
    session.add_all(
        [
            BatteryAnalysis(
                battery_id=battery_a.id,
                analysis_id=analysis_a.id,
                sequence=1,
                optional=False,
            ),
            BatteryAnalysis(
                battery_id=battery_b.id,
                analysis_id=analysis_b.id,
                sequence=1,
                optional=False,
            ),
        ]
    )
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
        "http": test_client,
        "client_token": _token(client_user, "Client"),
        "portal_token": _token(portal_user, portal_role.name),
        "editor_token": _token(editor_user, "Configuration Editor"),
        "battery_a": battery_a.id,
        "battery_b": battery_b.id,
        "analysis_a": analysis_a.id,
        "analysis_b": analysis_b.id,
        "name_a": battery_a.name,
        "method_a": method_a,
        "method_b": method_b,
        "assay_a": assay_a,
        "assay_b": assay_b,
        "desc_a": desc_a,
        "desc_b": desc_b,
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


def test_client_role_list_hides_battery_menu(battery_world):
    response = battery_world["http"].get(
        "/test-batteries",
        params={"page": 1, "size": 100},
        headers=_auth(battery_world["client_token"]),
    )
    _assert_menu_hidden(response, battery_world)


def test_client_role_name_filter_hides_battery_menu(battery_world):
    """A name query is not an authorization check."""
    response = battery_world["http"].get(
        "/test-batteries",
        params={"name": battery_world["name_a"], "page": 1, "size": 100},
        headers=_auth(battery_world["client_token"]),
    )
    _assert_menu_hidden(response, battery_world)


def test_client_role_detail_hides_methods_and_grouping(battery_world):
    response = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}",
        headers=_auth(battery_world["client_token"]),
    )
    _assert_menu_hidden(response, battery_world)


def test_client_role_analyses_hide_methods_and_grouping(battery_world):
    response = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}/analyses",
        headers=_auth(battery_world["client_token"]),
    )
    _assert_menu_hidden(response, battery_world)


def test_client_role_other_battery_analyses_stay_hidden(battery_world):
    """Reading one battery must not return the other battery's method."""
    response = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_b']}/analyses",
        headers=_auth(battery_world["client_token"]),
    )
    _assert_menu_hidden(response, battery_world)


def test_signed_in_reader_without_catalog_permission_cannot_read_menu(battery_world):
    headers = _auth(battery_world["portal_token"])
    listed = battery_world["http"].get(
        "/test-batteries",
        params={"page": 1, "size": 100},
        headers=headers,
    )
    detail = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}",
        headers=headers,
    )
    analyses = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}/analyses",
        headers=headers,
    )
    _assert_menu_hidden(listed, battery_world)
    _assert_menu_hidden(detail, battery_world)
    _assert_menu_hidden(analyses, battery_world)


def test_configuration_editor_reads_only_the_requested_battery(battery_world):
    headers = _auth(battery_world["editor_token"])
    detail = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}",
        headers=headers,
    )
    analyses = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}/analyses",
        headers=headers,
    )
    _assert_requested_composition(detail, battery_world, include_description=True)
    _assert_requested_composition(analyses, battery_world, include_description=False)


def test_anonymous_battery_reads_do_not_return_the_menu(battery_world):
    listed = battery_world["http"].get("/test-batteries")
    detail = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}"
    )
    analyses = battery_world["http"].get(
        f"/test-batteries/{battery_world['battery_a']}/analyses"
    )
    for response in (listed, detail, analyses):
        assert response.status_code == 401, response.text
        for secret in _secrets(battery_world):
            assert secret not in response.text
