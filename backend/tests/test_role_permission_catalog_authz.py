"""Per-role permission reads must use the same gate as the role and permission lists.

GET /roles and GET /permissions require user:manage or config:edit.
GET /roles/{role_id}/permissions must require that same permission for every
role id, including the ids seeded by the initial data migration. A signed-in
user who has neither permission must receive 403 and must not receive the
permission names stored for that role.

These tests fail while that read depends only on a signed-in user.
"""

from uuid import UUID, uuid4

from models.client import Client
from models.user import Permission, Role, User, role_permissions
from app.core.security import get_password_hash

# Fixed ids from backend/db/migrations/versions/0004_initial_data.py
ADMINISTRATOR_ROLE_ID = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
LAB_MANAGER_ROLE_ID = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
LAB_TECHNICIAN_ROLE_ID = UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")
CLIENT_ROLE_ID = UUID("dddddddd-dddd-dddd-dddd-dddddddddddd")

# Not a deployed credential. Login needs a value; this is an obvious placeholder.
PLACEHOLDER_PASSWORD = "placeholder-not-a-secret"

SEEDED_ROLE_PERMISSIONS = {
    ADMINISTRATOR_ROLE_ID: {
        "name": "Administrator",
        "permissions": frozenset({"user:manage", "config:edit", "sample:read", "result:review"}),
    },
    LAB_MANAGER_ROLE_ID: {
        "name": "Lab Manager",
        "permissions": frozenset({"project:manage", "result:review", "sample:read"}),
    },
    LAB_TECHNICIAN_ROLE_ID: {
        "name": "Lab Technician",
        "permissions": frozenset({"sample:create", "sample:read", "result:enter", "test:assign"}),
    },
    CLIENT_ROLE_ID: {
        "name": "Client",
        "permissions": frozenset({"sample:read"}),
    },
}

CUSTOM_ROLE_PERMISSION = "custom-catalog:marker"
INACTIVE_ROLE_PERMISSION = "inactive-catalog:marker"
RETIRED_PERMISSION = "retired-catalog:marker"


def _permission(db_session, name: str, *, active: bool = True) -> Permission:
    row = db_session.query(Permission).filter(Permission.name == name).one_or_none()
    if row is None:
        row = Permission(name=name, description=name, active=active)
        db_session.add(row)
        db_session.flush()
    else:
        row.active = active
    return row


def _role(db_session, role_id: UUID, name: str, permission_names, *, active: bool = True) -> Role:
    role = db_session.query(Role).filter(Role.id == role_id).one_or_none()
    if role is None:
        role = Role(id=role_id, name=name, description=name, active=active)
        db_session.add(role)
        db_session.flush()
    else:
        role.name = name
        role.active = active
    for permission_name in permission_names:
        permission = _permission(db_session, permission_name)
        exists = db_session.execute(
            role_permissions.select().where(
                role_permissions.c.role_id == role.id,
                role_permissions.c.permission_id == permission.id,
            )
        ).first()
        if exists is None:
            db_session.execute(
                role_permissions.insert().values(
                    role_id=role.id,
                    permission_id=permission.id,
                )
            )
    return role


def _user(db_session, org: Client, username: str, role: Role) -> User:
    user = User(
        name=username,
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
        active=True,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _login(client, username: str) -> dict:
    response = client.post(
        "/auth/login",
        json={"username": username, "password": PLACEHOLDER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["permissions"]
    return {"Authorization": f"Bearer {body['access_token']}"}


def _catalog(db_session):
    """Rows the open read returns: seeded roles, a custom role, and an inactive role."""
    org = Client(name=f"Catalog Lab {uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()

    seeded = {}
    for role_id, spec in SEEDED_ROLE_PERMISSIONS.items():
        seeded[role_id] = _role(
            db_session,
            role_id,
            spec["name"],
            spec["permissions"],
        )

    retired = _permission(db_session, RETIRED_PERMISSION, active=False)
    db_session.execute(
        role_permissions.insert().values(
            role_id=ADMINISTRATOR_ROLE_ID,
            permission_id=retired.id,
        )
    )

    custom_id = uuid4()
    custom = _role(
        db_session,
        custom_id,
        f"Custom catalog {custom_id.hex[:8]}",
        {CUSTOM_ROLE_PERMISSION},
    )
    inactive_id = uuid4()
    inactive = _role(
        db_session,
        inactive_id,
        f"Inactive catalog {inactive_id.hex[:8]}",
        {INACTIVE_ROLE_PERMISSION},
        active=False,
    )
    db_session.commit()
    return {
        "org": org,
        "seeded": seeded,
        "custom_id": custom.id,
        "inactive_id": inactive.id,
    }


def _permission_names(response) -> set:
    return {row["name"] for row in response.json()}


def _assert_hidden(response, forbidden_names) -> None:
    assert response.status_code == 403, response.text
    for name in forbidden_names:
        assert name not in response.text


def test_anonymous_role_permission_read_is_rejected(client, db_session):
    catalog = _catalog(db_session)
    response = client.get(f"/roles/{ADMINISTRATOR_ROLE_ID}/permissions")
    assert response.status_code == 401, response.text
    assert "user:manage" not in response.text
    assert catalog["custom_id"]


def test_client_portal_user_cannot_read_any_role_permission_set(client, db_session):
    """The attack path: sign in as the client role, then read each seeded role."""
    catalog = _catalog(db_session)
    portal = _user(db_session, catalog["org"], f"portal_{uuid4().hex[:8]}", catalog["seeded"][CLIENT_ROLE_ID])
    headers = _login(client, portal.username)
    login_permissions = set(client.get("/auth/me", headers=headers).json()["permissions"])
    assert login_permissions == {"sample:read"}
    assert client.get("/roles", headers=headers).status_code == 403
    assert client.get("/permissions", headers=headers).status_code == 403

    hidden = set()
    for spec in SEEDED_ROLE_PERMISSIONS.values():
        hidden.update(spec["permissions"])
    hidden.update({CUSTOM_ROLE_PERMISSION, INACTIVE_ROLE_PERMISSION, RETIRED_PERMISSION, "user:manage"})

    role_ids = [
        *SEEDED_ROLE_PERMISSIONS.keys(),
        catalog["custom_id"],
        catalog["inactive_id"],
        uuid4(),
    ]
    for role_id in role_ids:
        response = client.get(f"/roles/{role_id}/permissions", headers=headers)
        _assert_hidden(response, hidden)


def test_lab_technician_cannot_read_other_roles_permission_sets(client, db_session):
    """A bench user with several lab permissions still lacks the catalog gate."""
    catalog = _catalog(db_session)
    technician = _user(
        db_session,
        catalog["org"],
        f"bench_{uuid4().hex[:8]}",
        catalog["seeded"][LAB_TECHNICIAN_ROLE_ID],
    )
    headers = _login(client, technician.username)
    me = client.get("/auth/me", headers=headers).json()
    assert "user:manage" not in me["permissions"]
    assert "config:edit" not in me["permissions"]

    for role_id, spec in SEEDED_ROLE_PERMISSIONS.items():
        if role_id == LAB_TECHNICIAN_ROLE_ID:
            continue
        response = client.get(f"/roles/{role_id}/permissions", headers=headers)
        _assert_hidden(response, spec["permissions"])

    own = client.get(f"/roles/{LAB_TECHNICIAN_ROLE_ID}/permissions", headers=headers)
    _assert_hidden(own, SEEDED_ROLE_PERMISSIONS[LAB_TECHNICIAN_ROLE_ID]["permissions"])


def test_user_manage_reads_the_requested_role_not_the_caller_role(client, db_session):
    catalog = _catalog(db_session)
    reader_role = _role(
        db_session,
        uuid4(),
        f"User manage {uuid4().hex[:8]}",
        {"user:manage"},
    )
    reader = _user(db_session, catalog["org"], f"usermgr_{uuid4().hex[:8]}", reader_role)
    headers = _login(client, reader.username)
    assert set(client.get("/auth/me", headers=headers).json()["permissions"]) == {"user:manage"}

    manager = client.get(f"/roles/{LAB_MANAGER_ROLE_ID}/permissions", headers=headers)
    assert manager.status_code == 200, manager.text
    assert _permission_names(manager) == SEEDED_ROLE_PERMISSIONS[LAB_MANAGER_ROLE_ID]["permissions"]

    administrator = client.get(f"/roles/{ADMINISTRATOR_ROLE_ID}/permissions", headers=headers)
    assert administrator.status_code == 200, administrator.text
    assert _permission_names(administrator) == SEEDED_ROLE_PERMISSIONS[ADMINISTRATOR_ROLE_ID]["permissions"]
    assert RETIRED_PERMISSION not in _permission_names(administrator)

    custom = client.get(f"/roles/{catalog['custom_id']}/permissions", headers=headers)
    assert custom.status_code == 200, custom.text
    assert _permission_names(custom) == {CUSTOM_ROLE_PERMISSION}

    inactive = client.get(f"/roles/{catalog['inactive_id']}/permissions", headers=headers)
    assert inactive.status_code == 200, inactive.text
    assert _permission_names(inactive) == {INACTIVE_ROLE_PERMISSION}

    missing = client.get(f"/roles/{uuid4()}/permissions", headers=headers)
    assert missing.status_code == 404, missing.text


def test_config_edit_reads_the_requested_role_not_the_caller_role(client, db_session):
    catalog = _catalog(db_session)
    reader_role = _role(
        db_session,
        uuid4(),
        f"Config edit {uuid4().hex[:8]}",
        {"config:edit"},
    )
    reader = _user(db_session, catalog["org"], f"cfgedit_{uuid4().hex[:8]}", reader_role)
    headers = _login(client, reader.username)
    assert set(client.get("/auth/me", headers=headers).json()["permissions"]) == {"config:edit"}

    technician = client.get(f"/roles/{LAB_TECHNICIAN_ROLE_ID}/permissions", headers=headers)
    assert technician.status_code == 200, technician.text
    assert _permission_names(technician) == SEEDED_ROLE_PERMISSIONS[LAB_TECHNICIAN_ROLE_ID]["permissions"]

    client_role = client.get(f"/roles/{CLIENT_ROLE_ID}/permissions", headers=headers)
    assert client_role.status_code == 200, client_role.text
    assert _permission_names(client_role) == {"sample:read"}
    assert "config:edit" not in _permission_names(client_role)
