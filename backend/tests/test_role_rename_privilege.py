"""Role rename must not move administrator checks.

A signed-in user with config:edit and not user:manage can call PATCH /roles/{id}.
Several checks treat the role name Administrator (and Lab Manager) as the
authorization key, including require_role, the instrument maintenance flag,
is_system_client_or_admin, the name-template and custom-attribute reads, and
the database function is_admin().

These tests drive that API path. They fail while a rename changes who passes
those checks, and they pass once the rename is refused and the original
holders still pass.
"""

import uuid

from sqlalchemy import text

from app.core.security import get_password_hash
from models.client import Client
from models.custom_attributes_config import CustomAttributeConfig
from models.instrument import InstrumentMaintenanceSchedule
from models.lab_setting import LAB_SETTINGS_ID, LabSetting
from models.list import ListEntry
from models.name_template import NameTemplate
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant
from tests.test_instrument_tracking import _instrument, _login

# Obvious test placeholder. Not a deployed credential.
_PASSWORD = "pass-word-1"

_PROTECTED = (
    "Administrator",
    "Lab Manager",
    "Lab Technician",
    "Client",
    "Configuration Editor",
)


def _user(db, org, username, role, perms):
    _grant(
        db,
        role,
        [_get_or_create(db, Permission, name, name) for name in perms],
    )
    user = User(
        name=username,
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(_PASSWORD),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
    )
    db.add(user)
    db.commit()
    return user


def _role(db, name):
    return _get_or_create(db, Role, name, name)


def _names(db):
    db.expire_all()
    return {row.name: row for row in db.query(Role).all()}


def _sql_is_admin(db, user_id):
    db.execute(
        text("SELECT set_config('app.current_user_id', :v, true)"),
        {"v": str(user_id)},
    )
    return db.execute(text("SELECT is_admin()")).scalar() is True


def _refuse(response):
    """A refusal is a 4xx. A 2xx means the mutation or privileged call landed."""
    assert 400 <= response.status_code < 500, response.text


def test_config_editor_rename_does_not_transfer_administrator(
    client, db_session, test_org
):
    """The attack path: free the name Administrator, take it, then use it."""
    admin_role = _role(db_session, "Administrator")
    editor_role = _role(db_session, "Configuration Editor")
    admin = _user(
        db_session,
        test_org,
        "admin-holder",
        admin_role,
        ["config:edit", "user:manage"],
    )
    peer = _user(
        db_session,
        test_org,
        "admin-peer",
        admin_role,
        ["config:edit", "user:manage"],
    )
    editor = _user(
        db_session,
        test_org,
        "config-editor",
        editor_role,
        ["config:edit"],
    )
    admin_h = _login(client, admin.username, _PASSWORD)
    peer_h = _login(client, peer.username, _PASSWORD)
    editor_h = _login(client, editor.username, _PASSWORD)
    issued = client.post(
        "/auth/login",
        json={"username": editor.username, "password": _PASSWORD},
    )
    assert issued.status_code == 200, issued.text
    assert "user:manage" not in issued.json()["permissions"]
    assert issued.json()["role"] == "Configuration Editor"
    stale_editor_h = {
        "Authorization": f"Bearer {issued.json()['access_token']}"
    }

    other = Client(name=f"Other Org {uuid.uuid4().hex[:8]}")
    db_session.add(other)
    inactive_template = NameTemplate(
        id=uuid.uuid4(),
        name=f"inactive-template-{uuid.uuid4().hex[:8]}",
        entity_type="batch",
        template="BATCH-{SEQ}",
        description="inactive administrator-only row",
        active=False,
        created_by=admin.id,
        modified_by=admin.id,
    )
    inactive_attr = CustomAttributeConfig(
        id=uuid.uuid4(),
        name=f"inactive-attr-{uuid.uuid4().hex[:8]}",
        entity_type="samples",
        attr_name=f"hidden_{uuid.uuid4().hex[:8]}",
        data_type="text",
        validation_rules={},
        active=False,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add_all([inactive_template, inactive_attr])
    db_session.commit()

    zone = client.patch(
        "/v1/lab-settings",
        headers=admin_h,
        json={"timezone": "America/Chicago"},
    )
    assert zone.status_code == 200, zone.text
    inst = _instrument(client, admin_h)
    assert inst["maintenance_tracked"] is False

    def editor_cannot_act(headers):
        stolen_zone = client.patch(
            "/v1/lab-settings",
            headers=headers,
            json={"timezone": "Pacific/Honolulu"},
        )
        created = client.post(
            "/v1/instruments",
            headers=headers,
            json={
                "name": f"Tracked-{uuid.uuid4().hex[:8]}",
                "instrument_type_id": inst["instrument_type_id"],
                "maintenance_tracked": True,
            },
        )
        tracked = client.patch(
            f"/v1/instruments/{inst['id']}",
            headers=headers,
            json={"maintenance_tracked": True, "reason": "turn tracking on"},
        )
        clients = client.get("/clients", headers=headers)
        templates = client.get(
            "/admin/name-templates",
            headers=headers,
            params={"size": 100},
        )
        hidden = client.get(
            f"/admin/custom-attributes/{inactive_attr.id}",
            headers=headers,
        )
        _refuse(stolen_zone)
        _refuse(created)
        assert created.status_code == 403, created.text
        _refuse(tracked)
        assert tracked.status_code == 403, tracked.text
        assert clients.status_code == 200, clients.text
        assert str(other.id) not in {row["id"] for row in clients.json()}
        assert templates.status_code == 200, templates.text
        assert str(inactive_template.id) not in {
            row["id"] for row in templates.json()["templates"]
        }
        assert hidden.status_code == 404, hidden.text

    editor_cannot_act(editor_h)

    roles = client.get("/roles", headers=editor_h)
    assert roles.status_code == 200, roles.text
    by_name = {row["name"]: row["id"] for row in roles.json()}
    away = client.patch(
        f"/roles/{by_name['Administrator']}",
        headers=editor_h,
        json={"name": "Former Administrator"},
    )
    onto = client.patch(
        f"/roles/{by_name['Configuration Editor']}",
        headers=editor_h,
        json={"name": "Administrator"},
    )

    editor_again = _login(client, editor.username, _PASSWORD)
    fresh = client.post(
        "/auth/login",
        json={"username": editor.username, "password": _PASSWORD},
    )
    assert fresh.status_code == 200, fresh.text
    # Privilege is re-read from the database on the next request, including
    # a token issued before the rename. Neither request may act as admin.
    editor_cannot_act(editor_again)
    editor_cannot_act(stale_editor_h)

    peer_again = _login(client, peer.username, _PASSWORD)
    held = client.patch(
        "/v1/lab-settings",
        headers=peer_again,
        json={"timezone": "America/Denver"},
    )
    assert held.status_code == 200, held.text
    assert held.json()["timezone"] == "America/Denver"
    admin_again = _login(client, admin.username, _PASSWORD)
    tracked_by_holder = client.patch(
        f"/v1/instruments/{inst['id']}",
        headers=admin_again,
        json={"maintenance_tracked": True, "reason": "holder still can"},
    )
    assert tracked_by_holder.status_code == 200, tracked_by_holder.text
    assert tracked_by_holder.json()["maintenance_tracked"] is True
    visible = client.get(
        f"/admin/custom-attributes/{inactive_attr.id}",
        headers=admin_again,
    )
    assert visible.status_code == 200, visible.text
    listed = client.get(
        "/admin/name-templates",
        headers=admin_again,
        params={"size": 100},
    )
    assert str(inactive_template.id) in {
        row["id"] for row in listed.json()["templates"]
    }

    db_session.expire_all()
    saved = db_session.get(LabSetting, LAB_SETTINGS_ID)
    assert saved.timezone == "America/Denver"
    inst_row_tracked = client.get(
        f"/v1/instruments/{inst['id']}", headers=admin_again
    ).json()["maintenance_tracked"]
    assert inst_row_tracked is True

    names = _names(db_session)
    assert names["Administrator"].id == admin_role.id
    assert names["Configuration Editor"].id == editor_role.id
    assert names["Administrator"].active is True
    assert admin.role_id == admin_role.id
    assert peer.role_id == admin_role.id
    assert editor.role_id == editor_role.id
    assert _sql_is_admin(db_session, editor.id) is False
    assert _sql_is_admin(db_session, admin.id) is True
    assert _sql_is_admin(db_session, peer.id) is True
    assert fresh.json()["role"] == "Configuration Editor"
    _refuse(away)
    _refuse(onto)


def test_config_editor_rename_does_not_transfer_lab_manager(
    client, db_session, test_org
):
    """The same name check backs require_lab_manager, not only Administrator."""
    _role(db_session, "Administrator")
    manager_role = _role(db_session, "Lab Manager")
    editor_role = _role(db_session, "Configuration Editor")
    admin = _user(
        db_session,
        test_org,
        "admin-for-lab",
        _role(db_session, "Administrator"),
        ["config:edit", "user:manage"],
    )
    manager = _user(
        db_session, test_org, "lab-manager", manager_role, ["experiment:manage"]
    )
    editor = _user(
        db_session, test_org, "config-editor", editor_role, ["config:edit"]
    )
    admin_h = _login(client, admin.username, _PASSWORD)
    manager_h = _login(client, manager.username, _PASSWORD)
    editor_h = _login(client, editor.username, _PASSWORD)
    inst = _instrument(client, admin_h)
    kind = (
        db_session.query(ListEntry).filter(ListEntry.name == "PM").one()
    )
    schedules_before = db_session.query(InstrumentMaintenanceSchedule).count()

    seen = client.get("/v1/lab-settings", headers=manager_h)
    assert seen.status_code == 200, seen.text
    denied = client.get("/v1/lab-settings", headers=editor_h)
    assert denied.status_code == 403, denied.text

    roles = client.get("/roles", headers=editor_h)
    assert roles.status_code == 200, roles.text
    by_name = {row["name"]: row["id"] for row in roles.json()}
    away = client.patch(
        f"/roles/{by_name['Lab Manager']}",
        headers=editor_h,
        json={"name": "Former Lab Manager"},
    )
    onto = client.patch(
        f"/roles/{by_name['Configuration Editor']}",
        headers=editor_h,
        json={"name": "Lab Manager"},
    )

    editor_again = _login(client, editor.username, _PASSWORD)
    still_denied = client.get("/v1/lab-settings", headers=editor_again)
    schedule = client.post(
        "/v1/instrument-maintenance-schedules",
        headers=editor_again,
        json={
            "instrument_id": inst["id"],
            "kind_id": str(kind.id),
            "interval_days": 30,
        },
    )
    assert still_denied.status_code == 403, still_denied.text
    assert schedule.status_code == 403, schedule.text
    db_session.expire_all()
    assert (
        db_session.query(InstrumentMaintenanceSchedule).count() == schedules_before
    ), "maintenance schedule was created before the request was refused"
    manager_again = _login(client, manager.username, _PASSWORD)
    still_manager = client.get("/v1/lab-settings", headers=manager_again)
    assert still_manager.status_code == 200, still_manager.text
    created = client.post(
        "/v1/instrument-maintenance-schedules",
        headers=manager_again,
        json={
            "instrument_id": inst["id"],
            "kind_id": str(kind.id),
            "interval_days": 30,
        },
    )
    assert created.status_code == 201, created.text

    names = _names(db_session)
    assert names["Lab Manager"].id == manager_role.id
    assert names["Configuration Editor"].id == editor_role.id
    assert manager.role_id == manager_role.id
    assert editor.role_id == editor_role.id
    _refuse(away)
    _refuse(onto)


def test_user_manage_cannot_rename_protected_roles(client, db_session, test_org):
    """Renaming onto or away from a protected name is refused for user:manage too."""
    admin_role = _role(db_session, "Administrator")
    for name in _PROTECTED:
        _role(db_session, name)
    admin = _user(
        db_session,
        test_org,
        "admin-rename",
        admin_role,
        ["config:edit", "user:manage"],
    )
    headers = _login(client, admin.username, _PASSWORD)
    custom = client.post(
        "/roles",
        headers=headers,
        json={"name": f"Bench Aide {uuid.uuid4().hex[:8]}"},
    )
    assert custom.status_code == 201, custom.text
    custom_id = custom.json()["id"]
    custom_name = custom.json()["name"]

    renamed = client.patch(
        f"/roles/{custom_id}",
        headers=headers,
        json={"name": f"{custom_name} West"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == f"{custom_name} West"
    custom_name = renamed.json()["name"]

    listed = client.get("/roles", headers=headers)
    assert listed.status_code == 200, listed.text
    by_name = {row["name"]: row["id"] for row in listed.json()}
    attempts = []
    for name in _PROTECTED:
        away = client.patch(
            f"/roles/{by_name[name]}",
            headers=headers,
            json={"name": f"Former {name} {uuid.uuid4().hex[:4]}"},
        )
        onto = client.patch(
            f"/roles/{custom_id}",
            headers=headers,
            json={"name": name},
        )
        attempts.append((name, away.status_code, onto.status_code))

    names = _names(db_session)
    for name, away_status, onto_status in attempts:
        assert name in names, attempts
        assert names[name].id == uuid.UUID(by_name[name]), attempts
        assert names[name].active is True, attempts
        assert away_status >= 400, attempts
        assert onto_status >= 400, attempts
    custom_row = next(row for row in names.values() if str(row.id) == custom_id)
    assert custom_row.name == custom_name, custom_row.name


def test_config_editor_cannot_rename_or_deactivate_roles(
    client, db_session, test_org
):
    """config:edit does not rename or deactivate roles. user:manage still can."""
    admin_role = _role(db_session, "Administrator")
    editor_role = _role(db_session, "Configuration Editor")
    client_role = _role(db_session, "Client")
    admin = _user(
        db_session,
        test_org,
        "admin-deactivate",
        admin_role,
        ["config:edit", "user:manage"],
    )
    editor = _user(
        db_session, test_org, "config-editor", editor_role, ["config:edit"]
    )
    admin_h = _login(client, admin.username, _PASSWORD)
    editor_h = _login(client, editor.username, _PASSWORD)

    custom = client.post(
        "/roles",
        headers=admin_h,
        json={"name": f"Bench Aide {uuid.uuid4().hex[:8]}"},
    )
    assert custom.status_code == 201, custom.text
    custom_id = custom.json()["id"]
    custom_name = custom.json()["name"]

    renamed = client.patch(
        f"/roles/{custom_id}",
        headers=editor_h,
        json={"name": f"{custom_name} East"},
    )
    deactivated = client.patch(
        f"/roles/{custom_id}",
        headers=editor_h,
        json={"active": False},
    )
    deleted = client.delete(f"/roles/{custom_id}", headers=editor_h)
    protected_off = client.patch(
        f"/roles/{client_role.id}",
        headers=editor_h,
        json={"active": False},
    )
    protected_gone = client.delete(f"/roles/{client_role.id}", headers=editor_h)

    names = _names(db_session)
    custom_row = next(row for row in names.values() if str(row.id) == custom_id)
    assert custom_row.name == custom_name, custom_row.name
    assert custom_row.active is True, custom_row.active
    assert names["Client"].id == client_role.id
    assert names["Client"].active is True
    assert names["Configuration Editor"].id == editor_role.id
    _refuse(renamed)
    _refuse(deactivated)
    _refuse(deleted)
    _refuse(protected_off)
    _refuse(protected_gone)

    removed = client.delete(f"/roles/{custom_id}", headers=admin_h)
    assert removed.status_code == 204, removed.text
    names = _names(db_session)
    assert names[custom_name].active is False
