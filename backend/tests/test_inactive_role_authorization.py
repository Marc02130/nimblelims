"""An inactive role must not keep granting the access it had while active.

Deleting a role refuses while any active user is still assigned, then sets
``active`` false. Updating a role can set ``active`` false with those users
still assigned. Sign-in, later requests, and the database helpers that grant
access by role name only look at the user account and the role name.

These tests fail until that hole is closed. They must still fail if a check
uses a different role row than the one the user is assigned to, or if a
session issued while the role was active keeps working after it is turned off.
"""

from uuid import uuid4

from sqlalchemy import text

from app.core.security import get_password_hash, get_user_permissions
from app.routers.admin import is_administrator as admin_is_administrator
from app.routers.custom_attributes import is_administrator as attribute_is_administrator
from app.routers.instrument_catalog import _is_administrator
from app.core.rbac import is_system_client_or_admin
from models.client import Client
from models.user import Permission, Role, User, role_permissions

# Not a deployed credential. Login needs a value; this is an obvious placeholder.
PLACEHOLDER_PASSWORD = "placeholder-not-a-secret"

SYSTEM_CLIENT_ID = "00000000-0000-0000-0000-000000000001"
LAB_SETTINGS_ID = "b1a16ae0-0000-4000-8000-000000000001"

# Routes whose authorization is the signed-in user's current role, not a
# claim copied into the token at sign-in.
PROTECTED_ROUTES = (
    "/auth/me",
    "/users",
    "/samples",
    "/help",
    "/v1/lab-settings",
)


def _permission(db_session, name: str) -> Permission:
    row = db_session.query(Permission).filter(Permission.name == name).one_or_none()
    if row is None:
        row = Permission(name=name, description=name, active=True)
        db_session.add(row)
        db_session.flush()
    return row


def _role(db_session, name: str, permission_names, *, active: bool = True) -> Role:
    row = db_session.query(Role).filter(Role.name == name).one_or_none()
    if row is None:
        row = Role(name=name, description=name, active=active)
        db_session.add(row)
        db_session.flush()
    else:
        row.active = active
    for permission_name in permission_names:
        permission = _permission(db_session, permission_name)
        exists = db_session.execute(
            role_permissions.select().where(
                role_permissions.c.role_id == row.id,
                role_permissions.c.permission_id == permission.id,
            )
        ).first()
        if exists is None:
            db_session.execute(
                role_permissions.insert().values(
                    role_id=row.id,
                    permission_id=permission.id,
                )
            )
    return row


def _org(db_session) -> Client:
    org = Client(name=f"Inactive role lab {uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    return org


def _user(db_session, org: Client, role: Role, username: str) -> User:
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
    db_session.refresh(user)
    return user


def _login(client, username: str):
    return client.post(
        "/auth/login",
        json={"username": username, "password": PLACEHOLDER_PASSWORD},
    )


def _auth(client, username: str) -> dict:
    response = _login(client, username)
    assert response.status_code == 200, response.text
    body = response.json()
    assert "access_token" in body
    return {"Authorization": f"Bearer {body['access_token']}"}, body


def test_role_update_refuses_inactive_while_users_remain(client, db_session):
    """PATCH active false must not land while an active user still has the role."""
    org = _org(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit", "sample:read"])
    bench = _role(db_session, f"Bench {uuid4().hex[:8]}", ["sample:read"])
    admin = _user(db_session, org, admin_role, f"admin-{uuid4().hex[:8]}")
    holder = _user(db_session, org, bench, f"holder-{uuid4().hex[:8]}")
    headers, _body = _auth(client, admin.username)

    response = client.patch(f"/roles/{bench.id}", json={"active": False}, headers=headers)

    assert response.status_code == 400, response.text
    db_session.expire_all()
    stored = db_session.get(Role, bench.id)
    assert stored.active is True
    assert db_session.get(User, holder.id).role_id == bench.id
    still = client.get("/auth/me", headers=headers)
    assert still.status_code == 200, still.text


def test_role_update_allows_inactive_when_nobody_active_is_assigned(client, db_session):
    """The delete rule ignores inactive accounts. An empty role can be retired."""
    org = _org(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage"])
    empty = _role(db_session, f"Empty {uuid4().hex[:8]}", ["sample:read"])
    retired_account = _user(db_session, org, empty, f"gone-{uuid4().hex[:8]}")
    retired_account.active = False
    db_session.commit()
    admin = _user(db_session, org, admin_role, f"admin-{uuid4().hex[:8]}")
    headers, _body = _auth(client, admin.username)

    response = client.patch(f"/roles/{empty.id}", json={"active": False}, headers=headers)

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(Role, empty.id).active is False


def test_sign_in_and_later_requests_stop_when_the_assigned_role_is_inactive(client, db_session):
    """A token issued while the role was active must be refused after it is turned off."""
    org = _org(db_session)
    role = _role(
        db_session,
        "Administrator",
        ["user:manage", "config:edit", "sample:read", "sample:create"],
    )
    user = _user(db_session, org, role, f"admin-{uuid4().hex[:8]}")
    headers, body = _auth(client, user.username)
    assert body["role"] == "Administrator"
    assert "sample:read" in body["permissions"]
    db_session.expire_all()
    signed_in = db_session.get(User, user.id)
    recorded_login = signed_in.last_login
    assert recorded_login is not None

    role.active = False
    db_session.commit()
    db_session.expire_all()

    again = _login(client, user.username)
    assert again.status_code == 401, again.text
    assert "access_token" not in again.text
    assert "sample:read" not in again.text
    db_session.expire_all()
    assert db_session.get(User, user.id).last_login == recorded_login

    for path in PROTECTED_ROUTES:
        bearer = client.get(path, headers=headers)
        assert bearer.status_code == 401, f"{path} bearer {bearer.status_code} {bearer.text}"
        assert "sample:read" not in bearer.text
        cookie = client.get(path)
        assert cookie.status_code == 401, f"{path} cookie {cookie.status_code} {cookie.text}"


def test_request_uses_the_assigned_role_not_the_role_named_on_the_token(client, db_session):
    """The role checked at use is the user's current role row, not the token claim."""
    org = _org(db_session)
    active_role = _role(
        db_session,
        f"Shift lead {uuid4().hex[:8]}",
        ["sample:read", "user:manage"],
    )
    inactive_role = _role(
        db_session,
        f"Retired shift {uuid4().hex[:8]}",
        ["retired-role:marker", "sample:read", "user:manage"],
        active=False,
    )
    user = _user(db_session, org, active_role, f"shift-{uuid4().hex[:8]}")
    headers, body = _auth(client, user.username)
    assert body["role"] == active_role.name
    assert "retired-role:marker" not in body["permissions"]

    user.role_id = inactive_role.id
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Role, active_role.id).active is True
    assert db_session.get(User, user.id).role_id == inactive_role.id

    for path in ("/auth/me", "/users", "/samples"):
        response = client.get(path, headers=headers)
        assert response.status_code == 401, f"{path} {response.status_code} {response.text}"
        assert "retired-role:marker" not in response.text
        assert active_role.name not in response.text


def test_permission_and_role_name_helpers_ignore_an_inactive_role(db_session):
    """Helpers that grant access by role name must read that same role's active flag."""
    org = _org(db_session)
    inactive_admin = _role(
        db_session,
        "Administrator",
        ["inactive-only:marker", "user:manage", "config:edit"],
        active=False,
    )
    other = _role(
        db_session,
        f"Still active {uuid4().hex[:8]}",
        ["active-only:marker"],
        active=True,
    )
    user = _user(db_session, org, inactive_admin, f"retired-admin-{uuid4().hex[:8]}")
    db_session.refresh(user)

    names = set(get_user_permissions(user, db_session))
    assert "inactive-only:marker" not in names
    assert "active-only:marker" not in names
    assert admin_is_administrator(user, db_session) is False
    assert attribute_is_administrator(user, db_session) is False
    assert _is_administrator(user) is False
    assert is_system_client_or_admin(user) is False
    assert other.active is True


def _as_user(conn, user_id):
    conn.execute(text("SET ROLE app_test_role"))
    conn.execute(
        text("SELECT set_config('app.current_user_id', :v, true)"),
        {"v": str(user_id)},
    )


def _reset_role(conn):
    conn.execute(text("RESET ROLE"))


def _flag(conn, user_id, statement, params=None):
    _as_user(conn, user_id)
    value = conn.execute(text(statement), params or {}).scalar()
    _reset_role(conn)
    return value


def _count(conn, user_id, statement, params=None) -> int:
    return int(_flag(conn, user_id, statement, params) or 0)


def _role_id(conn, name: str):
    return conn.execute(
        text("SELECT id FROM roles WHERE name = :name"),
        {"name": name},
    ).scalar_one()


def _set_role_active(conn, name: str, active: bool) -> None:
    _reset_role(conn)
    conn.execute(
        text("UPDATE roles SET active = :active WHERE name = :name"),
        {"name": name, "active": active},
    )


def _insert_user(conn, username: str, role_name: str, client_id: str):
    user_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO users (
                id, name, username, email, password_hash, role_id, client_id,
                active, must_change_password, password_epoch
            )
            VALUES (
                :id, :name, :username, :email, :password_hash, :role_id, :client_id,
                true, false, 0
            )
            """
        ),
        {
            "id": str(user_id),
            "name": username,
            "username": username,
            "email": f"{username}@example.com",
            "password_hash": get_password_hash(PLACEHOLDER_PASSWORD),
            "role_id": str(_role_id(conn, role_name)),
            "client_id": client_id,
        },
    )
    return user_id


def _prepare_lab_clock(conn) -> None:
    conn.execute(
        text(
            """
            INSERT INTO lab_settings (id, timezone)
            VALUES (:id, 'UTC')
            ON CONFLICT (id) DO UPDATE SET timezone = 'UTC'
            """
        ),
        {"id": LAB_SETTINGS_ID},
    )


def test_inactive_administrator_loses_database_access(migrated_engine):
    """Role-name SQL and the policies that call it must follow roles.active."""
    suffix = uuid4().hex[:8]
    conn = migrated_engine.connect()
    trans = conn.begin()
    try:
        _prepare_lab_clock(conn)
        sponsor_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, active, billing_info)
                VALUES (:id, :name, true, '{}')
                """
            ),
            {"id": str(sponsor_id), "name": f"Sponsor {suffix}"},
        )
        admin_id = _insert_user(conn, f"adm-{suffix}", "Administrator", str(sponsor_id))
        tech_id = _insert_user(conn, f"tech-{suffix}", "Lab Technician", str(sponsor_id))

        list_id = uuid4()
        status_id = uuid4()
        sample_type_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO lists (id, name, active, created_at, modified_at)
                VALUES (:id, :name, true, NOW(), NOW())
                """
            ),
            {"id": str(list_id), "name": f"lists-{suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO list_entries (id, name, active, created_at, modified_at, list_id)
                VALUES
                    (:status, :status_name, true, NOW(), NOW(), :list_id),
                    (:kind, :kind_name, true, NOW(), NOW(), :list_id)
                """
            ),
            {
                "status": str(status_id),
                "status_name": f"status-{suffix}",
                "kind": str(sample_type_id),
                "kind_name": f"kind-{suffix}",
                "list_id": str(list_id),
            },
        )
        project_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO projects (
                    id, name, client_id, status, start_date, due_date, active,
                    created_at, modified_at
                )
                VALUES (
                    :id, :name, :client_id, :status, CURRENT_DATE, CURRENT_DATE, true,
                    NOW(), NOW()
                )
                """
            ),
            {
                "id": str(project_id),
                "name": f"project-{suffix}",
                "client_id": str(sponsor_id),
                "status": str(status_id),
            },
        )
        sample_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO samples (
                    id, name, sample_type, status, project_id, active,
                    created_by, modified_by, created_at, modified_at
                )
                VALUES (
                    :id, :name, :sample_type, :status, :project_id, true,
                    :owner, :owner, NOW(), NOW()
                )
                """
            ),
            {
                "id": str(sample_id),
                "name": f"sample-{suffix}",
                "sample_type": str(sample_type_id),
                "status": str(status_id),
                "project_id": str(project_id),
                "owner": str(tech_id),
            },
        )
        analysis_id = uuid4()
        analyte_id = uuid4()
        test_id = uuid4()
        result_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO analyses (id, name, active, created_by, modified_by, created_at, modified_at)
                VALUES (:id, :name, true, :owner, :owner, NOW(), NOW())
                """
            ),
            {"id": str(analysis_id), "name": f"analysis-{suffix}", "owner": str(tech_id)},
        )
        conn.execute(
            text(
                """
                INSERT INTO analytes (id, name, active, created_by, modified_by, created_at, modified_at)
                VALUES (:id, :name, true, :owner, :owner, NOW(), NOW())
                """
            ),
            {"id": str(analyte_id), "name": f"analyte-{suffix}", "owner": str(tech_id)},
        )
        conn.execute(
            text(
                """
                INSERT INTO tests (
                    id, name, sample_id, analysis_id, status, active,
                    created_by, modified_by, created_at, modified_at
                )
                VALUES (
                    :id, :name, :sample_id, :analysis_id, :status, true,
                    :owner, :owner, NOW(), NOW()
                )
                """
            ),
            {
                "id": str(test_id),
                "name": f"test-{suffix}",
                "sample_id": str(sample_id),
                "analysis_id": str(analysis_id),
                "status": str(status_id),
                "owner": str(tech_id),
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO results (
                    id, test_id, analyte_id, entered_by, entry_date, active,
                    created_at, modified_at, replicate
                )
                VALUES (
                    :id, :test_id, :analyte_id, :owner, CURRENT_DATE, true,
                    NOW(), NOW(), 1
                )
                """
            ),
            {
                "id": str(result_id),
                "test_id": str(test_id),
                "analyte_id": str(analyte_id),
                "owner": str(tech_id),
            },
        )
        help_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO help_entries (
                    id, name, description, section, content, role_filter, active,
                    created_at, modified_at
                )
                VALUES (
                    :id, :name, :name, :section, :name, 'Administrator', true,
                    NOW(), NOW()
                )
                """
            ),
            {
                "id": str(help_id),
                "name": f"help-{suffix}",
                "section": f"section-{suffix}",
            },
        )
        workflow_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO workflow_templates (
                    id, name, template_definition, active, created_by, modified_by
                )
                VALUES (:id, :name, '{}', true, :owner, :owner)
                """
            ),
            {"id": str(workflow_id), "name": f"workflow-{suffix}", "owner": str(admin_id)},
        )
        template_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO experiment_templates (
                    id, name, template_definition, active, created_by, modified_by
                )
                VALUES (:id, :name, '{}', true, :owner, :owner)
                """
            ),
            {"id": str(template_id), "name": f"template-{suffix}", "owner": str(tech_id)},
        )
        type_id = uuid4()
        container_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO container_types (id, name, rows, columns, active, created_at, modified_at)
                VALUES (:id, :name, 1, 1, true, NOW(), NOW())
                """
            ),
            {"id": str(type_id), "name": f"ctype-{suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO containers (
                    id, name, type_id, "row", "column", active,
                    created_by, modified_by, created_at, modified_at
                )
                VALUES (:id, :name, :type_id, 1, 1, true, :owner, :owner, NOW(), NOW())
                """
            ),
            {
                "id": str(container_id),
                "name": f"container-{suffix}",
                "type_id": str(type_id),
                "owner": str(admin_id),
            },
        )

        sample_sql = "SELECT count(*) FROM samples WHERE id = CAST(:id AS uuid)"
        result_sql = "SELECT count(*) FROM results WHERE id = CAST(:id AS uuid)"
        help_sql = "SELECT count(*) FROM help_entries WHERE id = CAST(:id AS uuid)"
        workflow_sql = "SELECT count(*) FROM workflow_templates WHERE id = CAST(:id AS uuid)"
        template_sql = "SELECT count(*) FROM experiment_templates WHERE id = CAST(:id AS uuid)"
        project_sql = "SELECT has_project_access(CAST(:id AS uuid))"
        fill_sql = (
            "SELECT creator_may_fill_container(CAST(:cid AS uuid), CAST(:uid AS uuid))"
        )
        ids = {"id": str(sample_id)}
        result_ids = {"id": str(result_id)}
        help_ids = {"id": str(help_id)}
        workflow_ids = {"id": str(workflow_id)}
        template_ids = {"id": str(template_id)}
        project_ids = {"id": str(project_id)}
        fill_ids = {"cid": str(container_id), "uid": str(admin_id)}

        assert _flag(conn, admin_id, "SELECT is_admin()") is True
        assert _count(conn, admin_id, sample_sql, ids) == 1
        assert _count(conn, admin_id, result_sql, result_ids) == 1
        assert _flag(conn, admin_id, "SELECT has_experiment_access()") is True
        assert _flag(conn, admin_id, "SELECT has_workflow_template_access()") is True
        assert _flag(conn, admin_id, "SELECT is_lab_manager_or_admin()") is True
        assert _flag(conn, admin_id, "SELECT has_config_edit()") is True
        assert _flag(conn, admin_id, "SELECT has_workflow_execute()") is True
        assert _flag(conn, admin_id, "SELECT has_param_def_read()") is True
        assert _flag(conn, admin_id, project_sql, project_ids) is True
        assert _flag(conn, admin_id, fill_sql, fill_ids) is True
        assert _count(conn, admin_id, help_sql, help_ids) == 1
        assert _count(conn, admin_id, workflow_sql, workflow_ids) == 1
        assert _count(conn, tech_id, template_sql, template_ids) == 1
        assert _count(conn, tech_id, sample_sql, ids) == 0

        _set_role_active(conn, "Administrator", False)

        assert _flag(conn, admin_id, "SELECT is_admin()") is False
        assert _count(conn, admin_id, sample_sql, ids) == 0
        assert _count(conn, admin_id, result_sql, result_ids) == 0
        assert _flag(conn, admin_id, "SELECT has_experiment_access()") is False
        assert _flag(conn, admin_id, "SELECT has_workflow_template_access()") is False
        assert _flag(conn, admin_id, "SELECT is_lab_manager_or_admin()") is False
        assert _flag(conn, admin_id, "SELECT has_config_edit()") is False
        assert _flag(conn, admin_id, "SELECT has_workflow_execute()") is False
        assert _flag(conn, admin_id, "SELECT has_param_def_read()") is False
        assert _flag(conn, admin_id, project_sql, project_ids) is False
        assert _flag(conn, admin_id, fill_sql, fill_ids) is False
        assert _count(conn, admin_id, help_sql, help_ids) == 0
        assert _count(conn, admin_id, workflow_sql, workflow_ids) == 0
        # The technician's own role is still active. Turning Administrator off
        # must not be implemented as "some other role is active".
        assert _flag(conn, tech_id, "SELECT has_experiment_access()") is True
        assert _count(conn, tech_id, template_sql, template_ids) == 1
        assert _flag(conn, tech_id, "SELECT is_admin()") is False

        _set_role_active(conn, "Administrator", True)
        assert _flag(conn, admin_id, "SELECT is_admin()") is True
        assert _count(conn, admin_id, sample_sql, ids) == 1
        assert _count(conn, admin_id, result_sql, result_ids) == 1
    finally:
        trans.rollback()
        conn.close()


def test_inactive_named_roles_lose_their_database_grants(migrated_engine):
    """Lab manager, lab technician, and client grants read that user's role row."""
    suffix = uuid4().hex[:8]
    conn = migrated_engine.connect()
    trans = conn.begin()
    try:
        tenant_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, active, billing_info)
                VALUES (:id, :name, true, '{}')
                """
            ),
            {"id": str(tenant_id), "name": f"Tenant {suffix}"},
        )
        manager_id = _insert_user(conn, f"mgr-{suffix}", "Lab Manager", str(tenant_id))
        tech_id = _insert_user(conn, f"tech-{suffix}", "Lab Technician", str(tenant_id))
        client_id = _insert_user(conn, f"client-{suffix}", "Client", str(tenant_id))
        system_tech_id = _insert_user(
            conn, f"sys-{suffix}", "Lab Technician", SYSTEM_CLIENT_ID
        )
        list_id = uuid4()
        status_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO lists (id, name, active, created_at, modified_at)
                VALUES (:id, :name, true, NOW(), NOW())
                """
            ),
            {"id": str(list_id), "name": f"status-list-{suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO list_entries (id, name, active, created_at, modified_at, list_id)
                VALUES (:id, :name, true, NOW(), NOW(), :list_id)
                """
            ),
            {"id": str(status_id), "name": f"open-{suffix}", "list_id": str(list_id)},
        )
        project_id = uuid4()
        conn.execute(
            text(
                """
                INSERT INTO projects (
                    id, name, client_id, status, start_date, due_date, active,
                    created_at, modified_at
                )
                VALUES (
                    :id, :name, :client_id, :status, CURRENT_DATE, CURRENT_DATE, true,
                    NOW(), NOW()
                )
                """
            ),
            {
                "id": str(project_id),
                "name": f"client-project-{suffix}",
                "client_id": str(tenant_id),
                "status": str(status_id),
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO project_users (project_id, user_id, granted_at)
                VALUES (:project_id, :user_id, NOW())
                """
            ),
            {"project_id": str(project_id), "user_id": str(tech_id)},
        )
        project_sql = "SELECT has_project_access(CAST(:id AS uuid))"
        project_ids = {"id": str(project_id)}

        assert _flag(conn, manager_id, "SELECT is_lab_manager_or_admin()") is True
        assert _flag(conn, tech_id, "SELECT has_experiment_access()") is True
        assert _flag(conn, tech_id, "SELECT has_workflow_template_access()") is True
        assert _flag(conn, tech_id, "SELECT has_workflow_execute()") is True
        assert _flag(conn, tech_id, project_sql, project_ids) is True
        assert _flag(conn, client_id, project_sql, project_ids) is True
        assert _flag(conn, system_tech_id, project_sql, project_ids) is True
        assert _flag(conn, client_id, "SELECT has_experiment_access()") is False

        _set_role_active(conn, "Lab Manager", False)
        assert _flag(conn, manager_id, "SELECT is_lab_manager_or_admin()") is False
        assert _flag(conn, tech_id, "SELECT has_experiment_access()") is True

        _set_role_active(conn, "Lab Technician", False)
        assert _flag(conn, tech_id, "SELECT has_experiment_access()") is False
        assert _flag(conn, tech_id, "SELECT has_workflow_template_access()") is False
        assert _flag(conn, tech_id, "SELECT has_workflow_execute()") is False
        assert _flag(conn, tech_id, "SELECT is_lab_manager_or_admin()") is False
        assert _flag(conn, tech_id, project_sql, project_ids) is False
        assert _flag(conn, system_tech_id, project_sql, project_ids) is False
        # Client access is the client role row, not the retired technician role.
        assert _flag(conn, client_id, project_sql, project_ids) is True

        _set_role_active(conn, "Client", False)
        assert _flag(conn, client_id, project_sql, project_ids) is False

        _set_role_active(conn, "Lab Technician", True)
        assert _flag(conn, tech_id, "SELECT has_experiment_access()") is True
        assert _flag(conn, tech_id, project_sql, project_ids) is True
        assert _flag(conn, client_id, project_sql, project_ids) is False
    finally:
        trans.rollback()
        conn.close()
