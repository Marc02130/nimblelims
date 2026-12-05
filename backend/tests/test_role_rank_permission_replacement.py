"""Role-grant replacement must honor role-name rank.

PUT /roles/{role_id}/permissions deletes every grant on the role in the URL
and inserts the submitted permission ids. It refuses an id the caller does
not already hold, and it does not apply the role-name rank check that create,
rename, and delete already apply. A signed-in Configuration Editor, the
seeded role that holds config:edit and not user:manage or schema:edit, can
therefore replace the Administrator role's grants with a shorter list or an
empty list. Permission checks read those grants. The name Administrator does
not keep the removed actions.

These tests sign in as that kind of user, take the role id from the role
list, and call the replacement endpoint and the configuring-agent apply
path, which calls the same function. They expect 403 and no write when the
target role's name ranks above the caller, including when the submitted list
only removes permissions, repeats the current grants, or is empty. A caller
of equal or lower rank can still replace grants within the permissions they
hold.

The tests fail while the replacement writes a higher role's grants.

Run (from backend/):

    python -m pytest tests/test_role_rank_permission_replacement.py -q --tb=line

Left untested, on purpose:
- POST, PATCH, and DELETE /roles. Those handlers already call
  ensure_role_names_within_caller before they change the role row.
- POST, PATCH, and DELETE /permissions. Those handlers edit the catalog
  row. They do not replace role_permissions grants.
- PUT /v1/schema/privileges. That writes a different grant table and
  requires schema:edit, which this caller does not hold.
- The Roles screen save button. It sends PATCH /roles/{id} before the
  permission replacement, and that PATCH already refuses a higher role
  name, so the button does not reach the replacement. The PUT is the
  entry point under test.
"""

from __future__ import annotations

import secrets
import string
from uuid import uuid4

import pytest

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import get_password_hash
from app.services.configuring_agent_apply import AtomicSession, execute_step
from models.user import Permission, Role, User, role_permissions

# Migration 0088_seed_config_editor.PERMISSIONS. user:manage and schema:edit are absent.
EDITOR_PERMISSIONS = (
    "config:edit",
    "sample:read",
    "test:read",
    "result:read",
    "project:read",
    "batch:read",
)
ADMINISTRATOR_EXTRA = ("user:manage", "schema:edit", "project:manage")
LAB_MANAGER_PERMISSIONS = ("project:manage", "sample:read", "result:review")
LAB_TECHNICIAN_PERMISSIONS = ("sample:create", "sample:read", "result:enter")
CLIENT_PERMISSIONS = ("sample:read",)
DECOY_PERMISSIONS = ("marker:keep", "config:edit")


def _runtime_secret() -> str:
    """A secret that exists only in this process. Nothing here is a stored credential."""
    alphabet = string.ascii_letters + string.digits + "!@#"
    while True:
        value = "".join(secrets.choice(alphabet) for _ in range(20))
        if (
            any(character.isupper() for character in value)
            and any(character.islower() for character in value)
            and any(character.isdigit() for character in value)
            and any(character in "!@#" for character in value)
        ):
            return value


def _permission(session: Session, name: str) -> Permission:
    row = session.query(Permission).filter(Permission.name == name).one_or_none()
    if row is None:
        row = Permission(name=name, description=name)
        session.add(row)
        session.flush()
    return row


def _role(session: Session, name: str, permission_names: tuple[str, ...]) -> Role:
    role = Role(name=name, description=name)
    session.add(role)
    session.flush()
    for permission_name in permission_names:
        permission = _permission(session, permission_name)
        session.execute(
            role_permissions.insert().values(role_id=role.id, permission_id=permission.id)
        )
    return role


def _user(session: Session, org_id, role: Role, label: str, digest: str) -> User:
    token = uuid4().hex[:10]
    username = f"{label}-{token}"
    row = User(
        name=f"{label} {token}",
        username=username,
        email=f"{username}@example.com",
        password_hash=digest,
        role_id=role.id,
        client_id=org_id,
        active=True,
        must_change_password=False,
        password_epoch=0,
    )
    session.add(row)
    session.flush()
    return row


def _role_state(session: Session) -> dict:
    """Every role's name, active flag, modifier, and grant names.

    Read after expire so a delete that was flushed or committed in this
    session is visible, including a delete that ran before a refusal.
    """
    session.expire_all()
    grants: dict = {}
    rows = (
        session.query(role_permissions.c.role_id, Permission.name)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .all()
    )
    for role_id, name in rows:
        grants.setdefault(role_id, set()).add(name)
    state = {}
    for role in session.query(Role).order_by(Role.name).all():
        state[role.id] = {
            "name": role.name,
            "active": bool(role.active),
            "modified_by": role.modified_by,
            "permissions": frozenset(grants.get(role.id, set())),
        }
    return state


def _world(session: Session, org, *, lab_manager_permissions: tuple[str, ...] = LAB_MANAGER_PERMISSIONS):
    secret = _runtime_secret()
    digest = get_password_hash(secret)
    editor_role = _role(session, "Configuration Editor", EDITOR_PERMISSIONS)
    administrator_role = _role(session, "Administrator", EDITOR_PERMISSIONS + ADMINISTRATOR_EXTRA)
    lab_manager_role = _role(session, "Lab Manager", lab_manager_permissions)
    technician_role = _role(session, "Lab Technician", LAB_TECHNICIAN_PERMISSIONS)
    client_role = _role(session, "Client", CLIENT_PERMISSIONS)
    decoy_role = _role(session, "Bench Marker", DECOY_PERMISSIONS)
    editor = _user(session, org.id, editor_role, "editor", digest)
    administrator = _user(session, org.id, administrator_role, "admin", digest)
    lab_manager = _user(session, org.id, lab_manager_role, "manager", digest)
    session.commit()
    return {
        "secret": secret,
        "editor": editor,
        "administrator": administrator,
        "lab_manager": lab_manager,
        "editor_role": editor_role,
        "administrator_role": administrator_role,
        "lab_manager_role": lab_manager_role,
        "technician_role": technician_role,
        "client_role": client_role,
        "decoy_role": decoy_role,
        "org_id": org.id,
    }


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _sign_in(client: TestClient, user: User, secret: str) -> dict[str, str]:
    response = client.post("/auth/login", json={"username": user.username, "password": secret})
    assert response.status_code == 200, response.status_code
    body = response.json()
    assert body["username"] == user.username
    assert body["role"] == user.role.name
    return _bearer(body["access_token"])


def _listed_role_id(client: TestClient, headers: dict[str, str], name: str) -> str:
    response = client.get("/roles", headers=headers)
    assert response.status_code == 200, response.status_code
    matches = [row for row in response.json() if row.get("name") == name]
    assert len(matches) == 1
    return str(matches[0]["id"])


def _listed_permission_ids(client: TestClient, headers: dict[str, str], role_id: str) -> list[str]:
    response = client.get(f"/roles/{role_id}/permissions", headers=headers)
    assert response.status_code == 200, response.status_code
    return [str(row["id"]) for row in response.json()]


def _permission_id(client: TestClient, headers: dict[str, str], name: str) -> str:
    response = client.get("/permissions", headers=headers)
    assert response.status_code == 200, response.status_code
    for row in response.json():
        if row.get("name") == name:
            return str(row["id"])
    raise AssertionError("permission was not listed")


def _replace(client: TestClient, headers: dict[str, str], role_id: str, permission_ids: list[str]):
    return client.put(
        f"/roles/{role_id}/permissions",
        headers=headers,
        json={"permission_ids": permission_ids},
    )


def _assert_unchanged(session: Session, before: dict, response, expected_status: int) -> None:
    """The refusal is the response. No role row, including a different id, was written."""
    assert _role_state(session) == before
    assert response.status_code == expected_status, response.status_code


def test_config_editor_cannot_replace_administrator_grants_with_held_subset(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert "config:edit" in me.json()["permissions"]
    assert "user:manage" not in me.json()["permissions"]
    assert "schema:edit" not in me.json()["permissions"]

    administrator_id = _listed_role_id(client, headers, "Administrator")
    editor_id = _listed_role_id(client, headers, "Configuration Editor")
    assert administrator_id == str(world["administrator_role"].id)
    assert editor_id == str(world["editor_role"].id)
    held_ids = _listed_permission_ids(client, headers, editor_id)
    assert held_ids
    before = _role_state(db_session)

    response = _replace(client, headers, administrator_id, held_ids)
    _assert_unchanged(db_session, before, response, 403)

    admin_headers = _sign_in(client, world["administrator"], world["secret"])
    admin_me = client.get("/auth/me", headers=admin_headers)
    assert admin_me.status_code == 200
    admin_permissions = set(admin_me.json()["permissions"])
    assert {"user:manage", "schema:edit", "config:edit"} <= admin_permissions
    editor_me = client.get("/auth/me", headers=headers)
    assert "user:manage" not in editor_me.json()["permissions"]
    assert "schema:edit" not in editor_me.json()["permissions"]

    username = f"hired-{uuid4().hex[:10]}"
    created = client.post(
        "/users",
        headers=admin_headers,
        json={
            "name": f"Hired {username}",
            "username": username,
            "email": f"{username}@example.com",
            "password": _runtime_secret(),
            "role_id": str(world["client_role"].id),
            "client_id": str(world["org_id"]),
        },
    )
    assert created.status_code == 201, created.status_code
    assert db_session.query(User).filter(User.username == username).count() == 1


def test_config_editor_cannot_clear_administrator_grants(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    administrator_id = _listed_role_id(client, headers, "Administrator")
    before = _role_state(db_session)

    response = _replace(client, headers, administrator_id, [])
    _assert_unchanged(db_session, before, response, 403)

    signed_in = client.post(
        "/auth/login",
        json={"username": world["administrator"].username, "password": world["secret"]},
    )
    assert signed_in.status_code == 200, signed_in.status_code
    permissions = set(signed_in.json()["permissions"])
    assert {"user:manage", "schema:edit", "config:edit"} <= permissions
    listed = client.get("/users", headers=_bearer(signed_in.json()["access_token"]))
    assert listed.status_code == 200, listed.status_code


def test_config_editor_cannot_rewrite_administrator_grants_in_place(
    client: TestClient, db_session: Session, test_org
):
    """Resubmitting the current ids still deletes and inserts. Rank must refuse first."""
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    administrator_id = _listed_role_id(client, headers, "Administrator")
    current_ids = _listed_permission_ids(client, headers, administrator_id)
    assert current_ids
    before = _role_state(db_session)
    assert before[world["administrator_role"].id]["modified_by"] is None

    response = _replace(client, headers, administrator_id, current_ids)
    _assert_unchanged(db_session, before, response, 403)
    assert _role_state(db_session)[world["administrator_role"].id]["modified_by"] is None


def test_config_editor_cannot_swap_lab_manager_grants_for_config_edit(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    lab_manager_id = _listed_role_id(client, headers, "Lab Manager")
    config_edit = _permission_id(client, headers, "config:edit")
    before = _role_state(db_session)
    assert "config:edit" not in before[world["lab_manager_role"].id]["permissions"]
    assert "project:manage" in before[world["lab_manager_role"].id]["permissions"]

    response = _replace(client, headers, lab_manager_id, [config_edit])
    _assert_unchanged(db_session, before, response, 403)


def test_config_editor_cannot_narrow_lab_technician_grants(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    technician_id = _listed_role_id(client, headers, "Lab Technician")
    sample_read = _permission_id(client, headers, "sample:read")
    before = _role_state(db_session)

    response = _replace(client, headers, technician_id, [sample_read])
    _assert_unchanged(db_session, before, response, 403)


def test_config_editor_cannot_clear_client_grants(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    client_role_id = _listed_role_id(client, headers, "Client")
    before = _role_state(db_session)

    response = _replace(client, headers, client_role_id, [])
    _assert_unchanged(db_session, before, response, 403)


def test_lab_manager_cannot_replace_administrator_grants(
    client: TestClient, db_session: Session, test_org
):
    """A caller named Lab Manager still ranks below Administrator when they hold config:edit."""
    world = _world(
        db_session,
        test_org,
        lab_manager_permissions=EDITOR_PERMISSIONS + ("user:manage",),
    )
    headers = _sign_in(client, world["lab_manager"], world["secret"])
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == "Lab Manager"
    assert "config:edit" in me.json()["permissions"]
    administrator_id = _listed_role_id(client, headers, "Administrator")
    held_ids = _listed_permission_ids(client, headers, str(world["lab_manager_role"].id))
    before = _role_state(db_session)

    response = _replace(client, headers, administrator_id, held_ids)
    _assert_unchanged(db_session, before, response, 403)


def test_configuring_agent_cannot_replace_administrator_grants(
    client: TestClient, db_session: Session, test_org
):
    """The agent apply path calls the same replacement after its own subset check."""
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["editor"], world["secret"])
    administrator_id = _listed_role_id(client, headers, "Administrator")
    held_ids = _listed_permission_ids(client, headers, str(world["editor_role"].id))
    before = _role_state(db_session)
    db_session.refresh(world["editor"])

    with pytest.raises(HTTPException) as caught:
        execute_step(
            AtomicSession(db_session),
            world["editor"],
            "PUT",
            f"/roles/{administrator_id}/permissions",
            {"permission_ids": held_ids},
        )
    assert caught.value.status_code == 403
    assert _role_state(db_session) == before


def test_config_editor_can_narrow_unranked_role_including_unheld_permission(
    client: TestClient, db_session: Session, test_org
):
    """Equal rank is not above the caller. Removing a permission they do not hold stays allowed."""
    world = _world(db_session, test_org)
    intake = _role(
        db_session,
        "Intake Clerk",
        EDITOR_PERMISSIONS + ("user:manage",),
    )
    db_session.commit()
    headers = _sign_in(client, world["editor"], world["secret"])
    intake_id = _listed_role_id(client, headers, "Intake Clerk")
    assert intake_id == str(intake.id)
    config_edit = _permission_id(client, headers, "config:edit")
    before = _role_state(db_session)

    response = _replace(client, headers, intake_id, [config_edit])
    assert response.status_code == 200, response.status_code
    after = _role_state(db_session)
    assert after[intake.id]["permissions"] == frozenset({"config:edit"})
    assert after[intake.id]["modified_by"] == world["editor"].id
    for role_id, row in before.items():
        if role_id == intake.id:
            continue
        assert after[role_id] == row
    editor_me = client.get("/auth/me", headers=headers)
    assert "user:manage" not in editor_me.json()["permissions"]


def test_administrator_can_remove_permission_from_own_role(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org)
    headers = _sign_in(client, world["administrator"], world["secret"])
    administrator_id = _listed_role_id(client, headers, "Administrator")
    current_ids = _listed_permission_ids(client, headers, administrator_id)
    schema_edit = _permission_id(client, headers, "schema:edit")
    assert schema_edit in current_ids
    kept = [permission_id for permission_id in current_ids if permission_id != schema_edit]
    before = _role_state(db_session)

    response = _replace(client, headers, administrator_id, kept)
    assert response.status_code == 200, response.status_code
    after = _role_state(db_session)
    assert "schema:edit" not in after[world["administrator_role"].id]["permissions"]
    assert "user:manage" in after[world["administrator_role"].id]["permissions"]
    assert after[world["administrator_role"].id]["modified_by"] == world["administrator"].id
    for role_id, row in before.items():
        if role_id == world["administrator_role"].id:
            continue
        assert after[role_id] == row


def test_lab_manager_can_narrow_lab_technician(
    client: TestClient, db_session: Session, test_org
):
    world = _world(db_session, test_org, lab_manager_permissions=EDITOR_PERMISSIONS)
    headers = _sign_in(client, world["lab_manager"], world["secret"])
    technician_id = _listed_role_id(client, headers, "Lab Technician")
    sample_read = _permission_id(client, headers, "sample:read")
    before = _role_state(db_session)

    response = _replace(client, headers, technician_id, [sample_read])
    assert response.status_code == 200, response.status_code
    after = _role_state(db_session)
    assert after[world["technician_role"].id]["permissions"] == frozenset({"sample:read"})
    assert after[world["technician_role"].id]["modified_by"] == world["lab_manager"].id
    for role_id, row in before.items():
        if role_id == world["technician_role"].id:
            continue
        assert after[role_id] == row
