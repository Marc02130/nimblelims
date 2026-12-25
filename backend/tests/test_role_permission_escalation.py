"""Role-permission replacement must not escalate a Configuration Editor.

PUT /roles/{role_id}/permissions currently accepts config:edit or user:manage and
replaces that role's grants with whatever permission ids the body lists. These
tests are the spec for closing that: the route is role:manage, the caller's own
role is refused, any permission id the caller does not already hold is refused,
and a refusal leaves the previous grants in place.

They fail while the current handler still writes the body's ids. The configuring
agent's own stop in ``escalation_gap`` is a different entry and is not what these
tests call.
"""

import secrets
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import get_password_hash, get_user_permissions
from models.client import Client
from models.user import Permission, Role, User, role_permissions


def _suffix() -> str:
    return uuid4().hex[:10]


def _permission(db: Session, name: str) -> Permission:
    row = db.query(Permission).filter(Permission.name == name).one_or_none()
    if row is None:
        row = Permission(name=name, description=name, active=True)
        db.add(row)
        db.flush()
    elif not row.active:
        row.active = True
        db.flush()
    return row


def _role(db: Session, label: str, perms: list[Permission]) -> Role:
    role = Role(name=f"{label}-{_suffix()}", description=label, active=True)
    db.add(role)
    db.flush()
    for perm in perms:
        db.execute(
            role_permissions.insert().values(role_id=role.id, permission_id=perm.id)
        )
    return role


def _user(db: Session, org: Client, role: Role, label: str) -> tuple[User, str]:
    password = secrets.token_urlsafe(18)
    user = User(
        name=f"{label}-{_suffix()}",
        username=f"{label}-{_suffix()}",
        email=f"{label}-{_suffix()}@example.com",
        password_hash=get_password_hash(password),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
        active=True,
    )
    db.add(user)
    db.commit()
    return user, password


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    response = client.post(
        "/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _grant_ids(db: Session, role_id) -> set:
    db.expire_all()
    rows = db.execute(
        role_permissions.select().where(role_permissions.c.role_id == role_id)
    ).all()
    return {row.permission_id for row in rows}


def _replace(
    client: TestClient,
    headers: dict[str, str],
    role_id,
    permission_ids: list,
    *,
    decoy_role_id=None,
) -> object:
    """PUT the path role. ``decoy_role_id`` is an extra body field the handler
    does not accept; a fix that updates that id instead of the path fails the
    grant assertions below.
    """
    body: dict = {"permission_ids": [str(item) for item in permission_ids]}
    if decoy_role_id is not None:
        body["role_id"] = str(decoy_role_id)
    return client.put(f"/roles/{role_id}/permissions", json=body, headers=headers)


def _catalog(client: TestClient, headers: dict[str, str]) -> list[dict]:
    response = client.get("/permissions", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


class TestConfigEditorCannotEscalate:
    """A signed-in config:edit user, the Configuration Editor case."""

    def test_own_role_keeps_its_grants_and_schema_edit_stays_forbidden(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        config_edit = _permission(db_session, "config:edit")
        sample_read = _permission(db_session, "sample:read")
        schema_edit = _permission(db_session, "schema:edit")
        user_manage = _permission(db_session, "user:manage")
        layout_edit = _permission(db_session, "layout:edit")
        _permission(db_session, "role:manage")
        role = _role(db_session, "config-editor", [config_edit, sample_read])
        decoy = _role(db_session, "decoy", [sample_read])
        user, password = _user(db_session, test_org, role, "config-editor")
        headers = _login(client, user.username, password)
        before = _grant_ids(db_session, role.id)
        decoy_before = _grant_ids(db_session, decoy.id)
        assert before == {config_edit.id, sample_read.id}

        catalog = _catalog(client, headers)
        catalog_ids = {row["id"] for row in catalog}
        assert str(schema_edit.id) in catalog_ids
        assert str(user_manage.id) in catalog_ids
        assert "schema:edit" not in {row["name"] for row in catalog if row["id"] in {str(item) for item in before}}

        response = _replace(
            client,
            headers,
            role.id,
            [row["id"] for row in catalog],
            decoy_role_id=decoy.id,
        )
        # Same token. get_user_permissions reads role_permissions, not the JWT.
        db_session.expire_all()
        reloaded = db_session.query(User).filter(User.id == user.id).one()
        held = set(get_user_permissions(reloaded, db_session))
        schema = client.get("/v1/schema/privileges", headers=headers)
        assert response.status_code == 403, (
            f"put={response.status_code} schema={schema.status_code} "
            f"schema_body={schema.text} held={sorted(held)}"
        )
        assert _grant_ids(db_session, role.id) == before
        assert _grant_ids(db_session, decoy.id) == decoy_before
        assert "schema:edit" not in held
        assert "user:manage" not in held
        assert "config:edit" in held
        assert schema.status_code == 403, schema.text
        assert "schema:edit" in schema.text

    def test_another_role_does_not_gain_unheld_permissions(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        config_edit = _permission(db_session, "config:edit")
        sample_read = _permission(db_session, "sample:read")
        schema_edit = _permission(db_session, "schema:edit")
        user_manage = _permission(db_session, "user:manage")
        editor_role = _role(db_session, "config-editor", [config_edit, sample_read])
        target = _role(db_session, "target", [sample_read])
        bystander = _role(db_session, "bystander", [sample_read])
        user, password = _user(db_session, test_org, editor_role, "config-editor")
        headers = _login(client, user.username, password)
        target_before = _grant_ids(db_session, target.id)
        bystander_before = _grant_ids(db_session, bystander.id)
        editor_before = _grant_ids(db_session, editor_role.id)

        response = _replace(
            client,
            headers,
            target.id,
            [config_edit.id, sample_read.id, schema_edit.id, user_manage.id],
            decoy_role_id=bystander.id,
        )
        switched = client.patch(
            f"/users/{user.id}",
            json={"role_id": str(target.id)},
            headers=headers,
        )
        schema = client.get("/v1/schema/privileges", headers=headers)
        assert response.status_code == 403, (
            f"put={response.status_code} patch={switched.status_code} "
            f"schema={schema.status_code} schema_body={schema.text} "
            f"target={_grant_ids(db_session, target.id)}"
        )
        assert _grant_ids(db_session, target.id) == target_before
        assert _grant_ids(db_session, bystander.id) == bystander_before
        assert _grant_ids(db_session, editor_role.id) == editor_before
        assert switched.status_code == 200, switched.text
        assert schema.status_code == 403, schema.text
        assert "schema:edit" in schema.text

    def test_empty_replacement_does_not_delete_existing_grants(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        config_edit = _permission(db_session, "config:edit")
        sample_read = _permission(db_session, "sample:read")
        editor_role = _role(db_session, "config-editor", [config_edit])
        target = _role(db_session, "target", [sample_read])
        user, password = _user(db_session, test_org, editor_role, "config-editor")
        headers = _login(client, user.username, password)
        before = _grant_ids(db_session, target.id)

        response = _replace(client, headers, target.id, [])
        assert response.status_code == 403, response.text
        assert _grant_ids(db_session, target.id) == before
        assert before == {sample_read.id}


class TestRoleManageBoundary:
    """role:manage is the gate. Holding the permission is not a blank check."""

    def test_user_manage_alone_cannot_replace_grants(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        user_manage = _permission(db_session, "user:manage")
        sample_read = _permission(db_session, "sample:read")
        actor_role = _role(db_session, "user-admin", [user_manage])
        target = _role(db_session, "target", [sample_read])
        user, password = _user(db_session, test_org, actor_role, "user-admin")
        headers = _login(client, user.username, password)
        before = _grant_ids(db_session, target.id)

        response = _replace(client, headers, target.id, [user_manage.id])
        assert response.status_code == 403, response.text
        assert _grant_ids(db_session, target.id) == before

    def test_own_role_is_refused_even_for_a_subset_already_held(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        role_manage = _permission(db_session, "role:manage")
        config_edit = _permission(db_session, "config:edit")
        sample_read = _permission(db_session, "sample:read")
        role = _role(
            db_session, "role-manager", [role_manage, config_edit, sample_read]
        )
        user, password = _user(db_session, test_org, role, "role-manager")
        headers = _login(client, user.username, password)
        before = _grant_ids(db_session, role.id)

        response = _replace(client, headers, role.id, [role_manage.id, config_edit.id])
        assert response.status_code == 403, response.text
        assert _grant_ids(db_session, role.id) == before

    def test_unheld_permission_is_refused_without_a_partial_write(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        role_manage = _permission(db_session, "role:manage")
        config_edit = _permission(db_session, "config:edit")
        schema_edit = _permission(db_session, "schema:edit")
        sample_read = _permission(db_session, "sample:read")
        actor_role = _role(db_session, "role-manager", [role_manage, config_edit])
        target = _role(db_session, "target", [sample_read])
        user, password = _user(db_session, test_org, actor_role, "role-manager")
        headers = _login(client, user.username, password)
        before = _grant_ids(db_session, target.id)

        response = _replace(
            client,
            headers,
            target.id,
            [config_edit.id, schema_edit.id],
        )
        assert response.status_code == 403, response.text
        assert _grant_ids(db_session, target.id) == before
        assert schema_edit.id not in _grant_ids(db_session, target.id)
        assert config_edit.id not in _grant_ids(db_session, target.id)

    def test_held_permissions_replace_only_the_role_in_the_path(
        self,
        client: TestClient,
        db_session: Session,
        test_org: Client,
    ):
        role_manage = _permission(db_session, "role:manage")
        config_edit = _permission(db_session, "config:edit")
        schema_edit = _permission(db_session, "schema:edit")
        sample_read = _permission(db_session, "sample:read")
        _permission(db_session, "user:manage")
        actor_role = _role(db_session, "role-manager", [role_manage, config_edit])
        target = _role(db_session, "target", [sample_read])
        bystander = _role(db_session, "bystander", [sample_read])
        manager, manager_password = _user(
            db_session, test_org, actor_role, "role-manager"
        )
        subject, subject_password = _user(db_session, test_org, target, "subject")
        manager_headers = _login(client, manager.username, manager_password)
        subject_headers = _login(client, subject.username, subject_password)
        denied = client.get("/permissions", headers=subject_headers)
        assert denied.status_code == 403, denied.text

        response = _replace(
            client,
            manager_headers,
            target.id,
            [config_edit.id],
            decoy_role_id=bystander.id,
        )
        assert response.status_code == 200, response.text
        assert _grant_ids(db_session, target.id) == {config_edit.id}
        assert _grant_ids(db_session, bystander.id) == {sample_read.id}
        assert schema_edit.id not in _grant_ids(db_session, target.id)
        assert _grant_ids(db_session, actor_role.id) == {role_manage.id, config_edit.id}

        db_session.expire_all()
        reloaded = db_session.query(User).filter(User.id == subject.id).one()
        held = set(get_user_permissions(reloaded, db_session))
        assert held == {"config:edit"}

        opened = client.get("/permissions", headers=subject_headers)
        assert opened.status_code == 200, opened.text
        schema = client.get("/v1/schema/privileges", headers=subject_headers)
        assert schema.status_code == 403, schema.text
        assert "schema:edit" in schema.text
