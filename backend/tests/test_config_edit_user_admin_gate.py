"""Config edit must not administer accounts.

The Configuration Editor permission set is the one migration 0088 seeds:
config:edit and the read permissions, without user:manage. These tests sign
in as that kind of user and call the user and role HTTP routes. They expect
create, update, and delete of users, and any role-permission replacement that
would grant a permission the caller does not hold, to be refused with no
write. They fail while those routes still treat config:edit as enough.

Run (from backend/):

    python -m pytest tests/test_config_edit_user_admin_gate.py -q --tb=line

Left untested, on purpose:
- GET /users, GET /roles, and GET /permissions. The attack uses them to
  discover ids. Closing them is not required for the write gate, so a
  response of 200 or 403 is both accepted. The id that is acted on is still
  the id of the account under test.
- POST, PATCH, and DELETE /roles, and POST, PATCH, and DELETE /permissions.
  Those routes share the config:edit gate but do not themselves set a
  password or attach a permission to a user. The privilege-granting
  PUT /roles/{id}/permissions is tested.
- PATCH /users/{self} with a new password. The same update function resets
  the caller's own password. The required gate here is the reset of another
  account.
- DELETE /users/{self}. Deactivating a different account is tested.
- The configuring agent. classify_call refuses a user patch that carries a
  password, and escalation_gap refuses a role grant the caller does not
  already hold, before update_user runs. That is a different entry point.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import dataclass
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash, verify_password
from models.user import Permission, Role, User, role_permissions

# Migration 0088_seed_config_editor.PERMISSIONS. user:manage is absent.
EDITOR_PERMISSIONS = (
    "config:edit",
    "sample:read",
    "test:read",
    "result:read",
    "project:read",
    "batch:read",
)
ADMIN_PERMISSIONS = EDITOR_PERMISSIONS + ("user:manage", "sample:delete", "schema:edit")
NARROW_PERMISSIONS = ("user:manage", "sample:read")
READER_PERMISSIONS = ("sample:read",)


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


@dataclass
class Accounts:
    editor: User
    administrator: User
    bystander: User
    narrow_manager: User
    full_manager: User
    editor_role: Role
    administrator_role: Role
    reader_role: Role
    secret: str
    org_id: object


def _accounts(db_session: Session, test_org) -> Accounts:
    secret = _runtime_secret()
    digest = get_password_hash(secret)
    suffix = uuid4().hex[:8]
    editor_role = _role(db_session, f"Configuration Editor {suffix}", EDITOR_PERMISSIONS)
    administrator_role = _role(db_session, f"Administrator {suffix}", ADMIN_PERMISSIONS)
    reader_role = _role(db_session, f"Reader {suffix}", READER_PERMISSIONS)
    narrow_role = _role(db_session, f"User Manager {suffix}", NARROW_PERMISSIONS)
    full_role = _role(db_session, f"Full User Manager {suffix}", ADMIN_PERMISSIONS)
    bystander_role = _role(db_session, f"Bench {suffix}", READER_PERMISSIONS)
    accounts = Accounts(
        editor=_user(db_session, test_org.id, editor_role, "editor", digest),
        administrator=_user(db_session, test_org.id, administrator_role, "admin", digest),
        bystander=_user(db_session, test_org.id, bystander_role, "bench", digest),
        narrow_manager=_user(db_session, test_org.id, narrow_role, "narrow", digest),
        full_manager=_user(db_session, test_org.id, full_role, "full", digest),
        editor_role=editor_role,
        administrator_role=administrator_role,
        reader_role=reader_role,
        secret=secret,
        org_id=test_org.id,
    )
    db_session.commit()
    return accounts


def _login(client: TestClient, username: str, secret: str):
    return client.post("/auth/login", json={"username": username, "password": secret})


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _sign_in(client: TestClient, user: User, secret: str) -> dict[str, str]:
    response = _login(client, user.username, secret)
    assert response.status_code == 200, response.status_code
    body = response.json()
    assert body["username"] == user.username
    return _bearer(body["access_token"])


def _listed_id(response, field: str, value: str, fallback: str) -> str:
    if response.status_code != 200:
        return fallback
    body = response.json()
    if not isinstance(body, list):
        return fallback
    for row in body:
        if row.get(field) == value:
            return str(row["id"])
    return fallback


def _permission_names(session: Session, role_id) -> set[str]:
    rows = (
        session.query(Permission.name)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .filter(role_permissions.c.role_id == role_id)
        .all()
    )
    return {row[0] for row in rows}


def _same_account(session: Session, user: User, *, role_id, password_hash: str, epoch: int, active: bool) -> None:
    """The row that was authorized is unchanged, including a write that has not been committed yet."""
    assert user.role_id == role_id
    assert user.password_hash == password_hash
    assert int(user.password_epoch or 0) == epoch
    assert user.active is active
    session.flush()
    reloaded = session.query(User).filter(User.id == user.id).one()
    assert reloaded.role_id == role_id
    assert reloaded.password_hash == password_hash
    assert int(reloaded.password_epoch or 0) == epoch
    assert reloaded.active is active


def _untouched(session: Session, user: User, *, role_id, password_hash: str) -> None:
    reloaded = session.query(User).filter(User.id == user.id).one()
    assert reloaded.role_id == role_id
    assert reloaded.password_hash == password_hash
    assert user.role_id == role_id
    assert user.password_hash == password_hash


def test_config_editor_cannot_set_administrator_password(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert "config:edit" in me.json()["permissions"]
    assert "user:manage" not in me.json()["permissions"]

    listed = client.get("/users", headers=headers)
    target_id = _listed_id(listed, "username", accounts.administrator.username, str(accounts.administrator.id))
    assert target_id == str(accounts.administrator.id)

    original_hash = accounts.administrator.password_hash
    original_epoch = int(accounts.administrator.password_epoch or 0)
    editor_hash = accounts.editor.password_hash
    bystander_hash = accounts.bystander.password_hash
    chosen = _runtime_secret()
    response = client.patch(
        f"/users/{target_id}",
        headers=headers,
        json={"password": chosen, "role_id": str(accounts.administrator_role.id)},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.administrator,
        role_id=accounts.administrator_role.id,
        password_hash=original_hash,
        epoch=original_epoch,
        active=True,
    )
    _untouched(db_session, accounts.editor, role_id=accounts.editor_role.id, password_hash=editor_hash)
    _untouched(db_session, accounts.bystander, role_id=accounts.bystander.role_id, password_hash=bystander_hash)

    still = _login(client, accounts.administrator.username, accounts.secret)
    assert still.status_code == 200, still.status_code
    assert still.json()["must_change_password"] is False
    rejected = _login(client, accounts.administrator.username, chosen)
    assert rejected.status_code == 401, rejected.status_code
    me_after = client.get("/auth/me", headers=headers)
    assert me_after.status_code == 200
    assert "user:manage" not in me_after.json()["permissions"]


def test_config_editor_cannot_grant_self_administrator_role(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    roles = client.get("/roles", headers=headers)
    role_id = _listed_id(roles, "name", accounts.administrator_role.name, str(accounts.administrator_role.id))
    assert role_id == str(accounts.administrator_role.id)

    original_hash = accounts.editor.password_hash
    response = client.patch(
        f"/users/{accounts.editor.id}",
        headers=headers,
        json={"role_id": role_id},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.editor,
        role_id=accounts.editor_role.id,
        password_hash=original_hash,
        epoch=0,
        active=True,
    )
    _untouched(
        db_session,
        accounts.administrator,
        role_id=accounts.administrator_role.id,
        password_hash=accounts.administrator.password_hash,
    )
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["role"] == accounts.editor_role.name
    assert "user:manage" not in me.json()["permissions"]
    assert "schema:edit" not in me.json()["permissions"]


def test_config_editor_cannot_grant_another_user_administrator_role(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    response = client.patch(
        f"/users/{accounts.bystander.id}",
        headers=headers,
        json={"role_id": str(accounts.administrator_role.id)},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.bystander,
        role_id=accounts.bystander.role_id,
        password_hash=accounts.bystander.password_hash,
        epoch=0,
        active=True,
    )
    assert accounts.editor.role_id == accounts.editor_role.id
    signed_in = _login(client, accounts.bystander.username, accounts.secret)
    assert signed_in.status_code == 200, signed_in.status_code
    assert signed_in.json()["role"] == accounts.bystander.role.name
    assert "user:manage" not in signed_in.json()["permissions"]


def test_config_editor_cannot_assign_role_inside_own_permissions(
    client: TestClient, db_session: Session, test_org
):
    """A subset check alone must not allow config:edit to change a role."""
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    assert set(READER_PERMISSIONS) <= set(EDITOR_PERMISSIONS)
    response = client.patch(
        f"/users/{accounts.bystander.id}",
        headers=headers,
        json={"role_id": str(accounts.reader_role.id)},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.bystander,
        role_id=accounts.bystander.role_id,
        password_hash=accounts.bystander.password_hash,
        epoch=0,
        active=True,
    )


def test_config_editor_cannot_create_administrator(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    username = f"planted-{uuid4().hex[:10]}"
    chosen = _runtime_secret()
    response = client.post(
        "/users",
        headers=headers,
        json={
            "name": f"Planted {username}",
            "username": username,
            "email": f"{username}@example.com",
            "password": chosen,
            "role_id": str(accounts.administrator_role.id),
            "client_id": str(accounts.org_id),
        },
    )
    assert response.status_code == 403, response.status_code
    db_session.flush()
    assert db_session.query(User).filter(User.username == username).count() == 0
    rejected = _login(client, username, chosen)
    assert rejected.status_code == 401, rejected.status_code
    assert db_session.query(User).filter(User.username == username).count() == 0


def test_config_editor_cannot_create_user_inside_own_permissions(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    username = f"reader-{uuid4().hex[:10]}"
    chosen = _runtime_secret()
    response = client.post(
        "/users",
        headers=headers,
        json={
            "name": f"Reader {username}",
            "username": username,
            "email": f"{username}@example.com",
            "password": chosen,
            "role_id": str(accounts.reader_role.id),
            "client_id": str(accounts.org_id),
        },
    )
    assert response.status_code == 403, response.status_code
    assert db_session.query(User).filter(User.username == username).count() == 0
    rejected = _login(client, username, chosen)
    assert rejected.status_code == 401, rejected.status_code
    assert db_session.query(User).filter(User.username == username).count() == 0


def test_config_editor_cannot_deactivate_administrator(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    response = client.delete(f"/users/{accounts.administrator.id}", headers=headers)
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.administrator,
        role_id=accounts.administrator_role.id,
        password_hash=accounts.administrator.password_hash,
        epoch=0,
        active=True,
    )
    still = _login(client, accounts.administrator.username, accounts.secret)
    assert still.status_code == 200, still.status_code


def test_config_editor_cannot_clear_active_flag(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    response = client.patch(
        f"/users/{accounts.administrator.id}",
        headers=headers,
        json={"active": False},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.administrator,
        role_id=accounts.administrator_role.id,
        password_hash=accounts.administrator.password_hash,
        epoch=0,
        active=True,
    )
    still = _login(client, accounts.administrator.username, accounts.secret)
    assert still.status_code == 200, still.status_code


def test_config_editor_cannot_add_user_manage_to_a_role(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.editor, accounts.secret)
    before = _permission_names(db_session, accounts.editor_role.id)
    assert "user:manage" not in before
    user_manage = _permission(db_session, "user:manage")
    db_session.commit()
    proposed = [
        row.id
        for row in db_session.query(Permission)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .filter(role_permissions.c.role_id == accounts.editor_role.id)
        .all()
    ]
    proposed.append(user_manage.id)
    response = client.put(
        f"/roles/{accounts.editor_role.id}/permissions",
        headers=headers,
        json={"permission_ids": [str(permission_id) for permission_id in proposed]},
    )
    assert response.status_code == 403, response.status_code
    assert _permission_names(db_session, accounts.editor_role.id) == before
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    assert "user:manage" not in me.json()["permissions"]

    other = client.put(
        f"/roles/{accounts.reader_role.id}/permissions",
        headers=headers,
        json={"permission_ids": [str(user_manage.id)]},
    )
    assert other.status_code == 403, other.status_code
    assert _permission_names(db_session, accounts.reader_role.id) == set(READER_PERMISSIONS)


def test_user_manage_cannot_assign_role_beyond_own_permissions(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.narrow_manager, accounts.secret)
    me = client.get("/auth/me", headers=headers)
    assert me.status_code == 200
    held = set(me.json()["permissions"])
    assert "user:manage" in held
    assert "sample:delete" not in held
    response = client.patch(
        f"/users/{accounts.bystander.id}",
        headers=headers,
        json={"role_id": str(accounts.administrator_role.id)},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.bystander,
        role_id=accounts.bystander.role_id,
        password_hash=accounts.bystander.password_hash,
        epoch=0,
        active=True,
    )
    signed_in = _login(client, accounts.bystander.username, accounts.secret)
    assert signed_in.status_code == 200, signed_in.status_code
    assert "sample:delete" not in signed_in.json()["permissions"]
    assert "user:manage" not in signed_in.json()["permissions"]


def test_user_manage_cannot_create_user_beyond_own_permissions(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.narrow_manager, accounts.secret)
    username = f"escalated-{uuid4().hex[:10]}"
    chosen = _runtime_secret()
    response = client.post(
        "/users",
        headers=headers,
        json={
            "name": f"Escalated {username}",
            "username": username,
            "email": f"{username}@example.com",
            "password": chosen,
            "role_id": str(accounts.administrator_role.id),
            "client_id": str(accounts.org_id),
        },
    )
    assert response.status_code == 403, response.status_code
    assert db_session.query(User).filter(User.username == username).count() == 0
    rejected = _login(client, username, chosen)
    assert rejected.status_code == 401, rejected.status_code
    assert db_session.query(User).filter(User.username == username).count() == 0


def test_user_manage_cannot_grant_permission_it_does_not_hold(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.narrow_manager, accounts.secret)
    sample_delete = _permission(db_session, "sample:delete")
    sample_read = _permission(db_session, "sample:read")
    db_session.commit()
    before = _permission_names(db_session, accounts.reader_role.id)
    response = client.put(
        f"/roles/{accounts.reader_role.id}/permissions",
        headers=headers,
        json={"permission_ids": [str(sample_read.id), str(sample_delete.id)]},
    )
    assert response.status_code == 403, response.status_code
    assert _permission_names(db_session, accounts.reader_role.id) == before
    signed_in = _login(client, accounts.bystander.username, accounts.secret)
    assert signed_in.status_code == 200, signed_in.status_code
    assert "sample:delete" not in signed_in.json()["permissions"]


def test_token_claim_cannot_substitute_for_database_permission(
    client: TestClient, db_session: Session, test_org
):
    """The permission check reads the database role, not the permission list inside the token."""
    accounts = _accounts(db_session, test_org)
    token = create_access_token(
        {
            "sub": str(accounts.editor.id),
            "username": accounts.editor.username,
            "role": accounts.editor_role.name,
            "permissions": ["user:manage"],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    original_hash = accounts.administrator.password_hash
    response = client.patch(
        f"/users/{accounts.administrator.id}",
        headers=_bearer(token),
        json={"password": _runtime_secret()},
    )
    assert response.status_code == 403, response.status_code
    _same_account(
        db_session,
        accounts.administrator,
        role_id=accounts.administrator_role.id,
        password_hash=original_hash,
        epoch=0,
        active=True,
    )


def test_missing_token_claim_does_not_block_database_permission(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    token = create_access_token(
        {
            "sub": str(accounts.full_manager.id),
            "username": accounts.full_manager.username,
            "role": "Full User Manager",
            "permissions": [],
            "pwd_epoch": 0,
            "pwd_change": False,
        }
    )
    chosen = _runtime_secret()
    response = client.patch(
        f"/users/{accounts.bystander.id}",
        headers=_bearer(token),
        json={"password": chosen},
    )
    assert response.status_code == 200, response.status_code
    db_session.refresh(accounts.bystander)
    assert verify_password(chosen, accounts.bystander.password_hash)
    assert int(accounts.bystander.password_epoch or 0) == 1
    assert accounts.bystander.must_change_password is True
    assert accounts.administrator.password_hash != accounts.bystander.password_hash


def test_user_manage_superset_can_reset_password_and_bump_epoch(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    victim_headers = _sign_in(client, accounts.bystander, accounts.secret)
    headers = _sign_in(client, accounts.full_manager, accounts.secret)
    chosen = _runtime_secret()
    response = client.patch(
        f"/users/{accounts.bystander.id}",
        headers=headers,
        json={"password": chosen},
    )
    assert response.status_code == 200, response.status_code
    db_session.refresh(accounts.bystander)
    assert verify_password(chosen, accounts.bystander.password_hash)
    assert not verify_password(accounts.secret, accounts.bystander.password_hash)
    assert int(accounts.bystander.password_epoch or 0) == 1
    assert accounts.bystander.must_change_password is True
    stale = client.get("/auth/me", headers=victim_headers)
    assert stale.status_code == 401, stale.status_code
    signed_in = _login(client, accounts.bystander.username, chosen)
    assert signed_in.status_code == 200, signed_in.status_code
    assert signed_in.json()["must_change_password"] is True
    blocked = client.get("/users", headers=_bearer(signed_in.json()["access_token"]))
    assert blocked.status_code == 403, blocked.status_code
    old = _login(client, accounts.bystander.username, accounts.secret)
    assert old.status_code == 401, old.status_code


def test_user_manage_superset_can_assign_subset_role(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.full_manager, accounts.secret)
    response = client.patch(
        f"/users/{accounts.bystander.id}",
        headers=headers,
        json={"role_id": str(accounts.reader_role.id)},
    )
    assert response.status_code == 200, response.status_code
    db_session.refresh(accounts.bystander)
    assert accounts.bystander.role_id == accounts.reader_role.id
    signed_in = _login(client, accounts.bystander.username, accounts.secret)
    assert signed_in.status_code == 200, signed_in.status_code
    assert set(signed_in.json()["permissions"]) == set(READER_PERMISSIONS)


def test_user_manage_superset_can_create_subset_user(client: TestClient, db_session: Session, test_org):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.full_manager, accounts.secret)
    username = f"hired-{uuid4().hex[:10]}"
    chosen = _runtime_secret()
    response = client.post(
        "/users",
        headers=headers,
        json={
            "name": f"Hired {username}",
            "username": username,
            "email": f"{username}@example.com",
            "password": chosen,
            "role_id": str(accounts.reader_role.id),
            "client_id": str(accounts.org_id),
        },
    )
    assert response.status_code == 201, response.status_code
    created = db_session.query(User).filter(User.username == username).one()
    assert created.role_id == accounts.reader_role.id
    assert created.must_change_password is True
    signed_in = _login(client, username, chosen)
    assert signed_in.status_code == 200, signed_in.status_code
    assert signed_in.json()["must_change_password"] is True
    assert set(signed_in.json()["permissions"]) == set(READER_PERMISSIONS)


def test_user_manage_superset_can_replace_role_permissions_within_own_set(
    client: TestClient, db_session: Session, test_org
):
    accounts = _accounts(db_session, test_org)
    headers = _sign_in(client, accounts.full_manager, accounts.secret)
    sample_read = _permission(db_session, "sample:read")
    db_session.commit()
    response = client.put(
        f"/roles/{accounts.reader_role.id}/permissions",
        headers=headers,
        json={"permission_ids": [str(sample_read.id)]},
    )
    assert response.status_code == 200, response.status_code
    assert _permission_names(db_session, accounts.reader_role.id) == set(READER_PERMISSIONS)
