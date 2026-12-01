"""Permission catalog renames must not retarget a role grant.

A Configuration Editor holds ``config:edit`` by permission id. PATCH
``/permissions/{id}`` accepts a new name when that string is unique.
``get_user_permissions`` later returns the live name on the same row, and
``require_permission`` / ``require_any_permission`` (both the copy in
``app.core.rbac`` and the copy in ``app.core.security``) allow the request
when that string matches.

These tests are the spec for a fix. They fail while a signed-in holder of
``config:edit`` can move a built-in name aside and copy it onto the row their
role already has. They pass when that rename does not stick and the
privileged call stays forbidden. A description-only edit of the same row
still succeeds.

Not covered here, because they are not this rename:

* ``PUT /roles/{id}/permissions`` assigns permission ids directly. That is a
  separate grant path.
* User create/update routes already accept ``config:edit`` or
  ``user:manage``, so copying the name ``user:manage`` does not open a route
  this role could not already call.
* The configuring-agent gate requires the name ``config:edit``. After this
  alias that gate closes; it is not how the schema call is reached.
* Other name checks (``sample:create``, ``result:enter``, ``result:review``,
  ``batch:*``, ``test:assign``) use the same ``get_user_permissions`` list.
  The cases below hit both ``require_permission`` implementations, the
  any-of check, and the schema DDL function the product ships.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import get_user_permissions
from app.routers.auth import _issue_token
from models.project import Project
from models.ui_schema import SchemaLayout, SchemaTable
from models.user import Permission, Role, User, role_permissions
from models.workflow import WorkflowInstance, WorkflowTemplate
from tests._fk_helpers import get_or_create_list_entry

# Migration marker. Not a password. Login is not used; tokens are issued the
# same way ``/auth/login`` embeds ``get_user_permissions``.
_LOCKED_HASH = "!seed-locked"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _shipped_ui_schema_create_table_sql() -> str:
    """The function body shipped in migration 0080, not a rewritten copy."""
    path = (
        Path(__file__).resolve().parents[1]
        / "db"
        / "migrations"
        / "versions"
        / "0080_ui_schema_ddl.py"
    )
    source = path.read_text()
    start = source.index("CREATE OR REPLACE FUNCTION ui_schema_create_table(p_physical text)")
    end = source.index("CREATE OR REPLACE FUNCTION ui_schema_add_column", start)
    statement = source[start:end].strip()
    if statement.endswith(";"):
        statement = statement[:-1].rstrip()
    return statement


def _install_shipped_create_table(db_session: Session) -> None:
    """create_all() does not install migration functions. Load the shipped one.

    The DBAPI cursor stores ``%`` in the function body as written. ``format()``
    in that body then substitutes identifiers. Doubling the percent signs would
    make ``format()`` emit a literal ``%I`` and the CREATE TABLE would fail.
    """
    raw = db_session.connection().connection
    cursor = raw.cursor()
    try:
        cursor.execute(_shipped_ui_schema_create_table_sql())
    finally:
        cursor.close()


def _editor(db_session: Session, test_admin_user: User) -> User:
    """A user whose only grant is the existing ``config:edit`` row."""
    suffix = uuid4().hex[:8]
    role = Role(name=f"Configuration Editor {suffix}", description="config:edit only")
    db_session.add(role)
    db_session.flush()
    held = db_session.query(Permission).filter(Permission.name == "config:edit").one()
    db_session.execute(
        role_permissions.insert().values(role_id=role.id, permission_id=held.id)
    )
    user = User(
        name=f"Config Editor {suffix}",
        username=f"config-editor-{suffix}",
        email=f"config-editor-{suffix}@example.com",
        password_hash=_LOCKED_HASH,
        role_id=role.id,
        client_id=test_admin_user.client_id,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _login_token(db_session: Session, user: User) -> str:
    """Issue a token the way ``/auth/login`` does, from the live permission names."""
    db_session.refresh(user)
    permissions = get_user_permissions(user, db_session)
    return _issue_token(user, permissions, must_change=False)


def _catalog(client: TestClient, token: str) -> dict[str, str]:
    listed = client.get("/permissions", headers=_auth(token))
    assert listed.status_code == 200, listed.text
    return {row["name"]: row["id"] for row in listed.json()}


def _rename_attack(client: TestClient, token: str, catalog: dict[str, str], target: str) -> None:
    """The reported steps: move ``target`` aside, then copy it onto ``config:edit``."""
    displaced = f"{target}-displaced-{uuid4().hex[:8]}"
    first = client.patch(
        f"/permissions/{catalog[target]}",
        json={"name": displaced},
        headers=_auth(token),
    )
    second = client.patch(
        f"/permissions/{catalog['config:edit']}",
        json={"name": target},
        headers=_auth(token),
    )
    assert first.status_code < 500, first.text
    assert second.status_code < 500, second.text


def _assert_catalog_unchanged(
    db_session: Session,
    user: User,
    catalog: dict[str, str],
    target: str,
) -> None:
    db_session.expire_all()
    held = db_session.get(Permission, catalog["config:edit"])
    victim = db_session.get(Permission, catalog[target])
    assert held is not None and held.name == "config:edit"
    assert victim is not None and victim.name == target
    linked = {
        row[0]
        for row in db_session.execute(
            role_permissions.select().where(role_permissions.c.role_id == user.role_id)
        )
    }
    assert held.id in linked
    assert victim.id not in linked
    assert target not in get_user_permissions(user, db_session)
    assert "config:edit" in get_user_permissions(user, db_session)


def test_description_edit_does_not_rename(
    client: TestClient, db_session: Session, test_admin_user: User
):
    user = _editor(db_session, test_admin_user)
    token = _login_token(db_session, user)
    catalog = _catalog(client, token)
    updated = client.patch(
        f"/permissions/{catalog['config:edit']}",
        json={"description": "still config edit"},
        headers=_auth(token),
    )
    assert updated.status_code == 200, updated.text
    db_session.expire_all()
    row = db_session.get(Permission, catalog["config:edit"])
    assert row is not None
    assert row.name == "config:edit"
    assert row.description == "still config edit"


def test_config_editor_cannot_rename_into_schema_edit(
    client: TestClient, db_session: Session, test_admin_user: User
):
    """POST /v1/schema/tables runs ui_schema_create_table after schema:edit."""
    _install_shipped_create_table(db_session)
    user = _editor(db_session, test_admin_user)
    before = _login_token(db_session, user)
    display = f"Escalation {uuid4().hex[:8]}"
    physical = "x_" + display.strip().lower().replace(" ", "_")
    blocked = client.post(
        "/v1/schema/tables",
        json={"display_name": display, "physical_name": physical},
        headers=_auth(before),
    )
    assert blocked.status_code == 403, blocked.text

    catalog = _catalog(client, before)
    _rename_attack(client, before, catalog, "schema:edit")

    fresh = _login_token(db_session, user)
    created = client.post(
        "/v1/schema/tables",
        json={"display_name": display, "physical_name": physical},
        headers=_auth(fresh),
    )
    assert created.status_code == 403, created.text
    _assert_catalog_unchanged(db_session, user, catalog, "schema:edit")
    db_session.expire_all()
    assert (
        db_session.query(SchemaTable).filter(SchemaTable.physical_name == physical).count()
        == 0
    )
    present = db_session.execute(
        text("SELECT to_regclass(:name)"),
        {"name": f"public.{physical}"},
    ).scalar()
    assert present is None


def test_config_editor_cannot_rename_into_layout_edit(
    client: TestClient, db_session: Session, test_admin_user: User
):
    """PUT /v1/schema/layouts uses require_any_permission(schema:edit, layout:edit)."""
    user = _editor(db_session, test_admin_user)
    before = _login_token(db_session, user)
    body = {"role_id": str(user.role_id), "screen_key": "receive", "fields": []}
    blocked = client.put("/v1/schema/layouts", json=body, headers=_auth(before))
    assert blocked.status_code == 403, blocked.text

    catalog = _catalog(client, before)
    _rename_attack(client, before, catalog, "layout:edit")

    fresh = _login_token(db_session, user)
    written = client.put("/v1/schema/layouts", json=body, headers=_auth(fresh))
    assert written.status_code == 403, written.text
    _assert_catalog_unchanged(db_session, user, catalog, "layout:edit")
    db_session.expire_all()
    assert (
        db_session.query(SchemaLayout)
        .filter(SchemaLayout.role_id == user.role_id, SchemaLayout.screen_key == "receive")
        .count()
        == 0
    )


def test_config_editor_cannot_rename_into_project_manage(
    client: TestClient, db_session: Session, test_admin_user: User
):
    """POST /projects checks rbac.require_permission('project:manage')."""
    user = _editor(db_session, test_admin_user)
    status_row = get_or_create_list_entry(db_session, "project_status", "Active")
    db_session.commit()
    payload = {
        "name": f"Escalated Project {uuid4().hex[:8]}",
        "start_date": datetime.now().isoformat(),
        "client_id": str(user.client_id),
        "status": str(status_row.id),
    }
    before = _login_token(db_session, user)
    blocked = client.post("/projects", json=payload, headers=_auth(before))
    assert blocked.status_code == 403, blocked.text

    catalog = _catalog(client, before)
    _rename_attack(client, before, catalog, "project:manage")

    fresh = _login_token(db_session, user)
    created = client.post("/projects", json=payload, headers=_auth(fresh))
    assert created.status_code == 403, created.text
    _assert_catalog_unchanged(db_session, user, catalog, "project:manage")
    db_session.expire_all()
    assert db_session.query(Project).filter(Project.name == payload["name"]).count() == 0


def test_config_editor_cannot_rename_into_experiment_manage(
    client: TestClient, db_session: Session, test_admin_user: User
):
    """POST /v1/eln-process-definitions checks rbac.require_experiment_manage."""
    user = _editor(db_session, test_admin_user)
    before = _login_token(db_session, user)
    payload = {"name": f"Escalated Process {uuid4().hex[:8]}"}
    blocked = client.post(
        "/v1/eln-process-definitions",
        json=payload,
        headers=_auth(before),
    )
    assert blocked.status_code == 403, blocked.text

    catalog = _catalog(client, before)
    _rename_attack(client, before, catalog, "experiment:manage")

    fresh = _login_token(db_session, user)
    created = client.post(
        "/v1/eln-process-definitions",
        json=payload,
        headers=_auth(fresh),
    )
    assert created.status_code == 403, created.text
    _assert_catalog_unchanged(db_session, user, catalog, "experiment:manage")


def test_config_editor_cannot_rename_into_experiment_publish(
    client: TestClient, db_session: Session, test_admin_user: User
):
    """PATCH /v1/lims-runs/{id}/complete uses security.require_permission.

    That is the second copy of the name check, not the rbac wrapper.
    """
    user = _editor(db_session, test_admin_user)
    before = _login_token(db_session, user)
    missing = str(uuid4())
    blocked = client.patch(
        f"/v1/lims-runs/{missing}/complete",
        headers=_auth(before),
    )
    assert blocked.status_code == 403, blocked.text

    catalog = _catalog(client, before)
    _rename_attack(client, before, catalog, "experiment:publish")

    fresh = _login_token(db_session, user)
    opened = client.patch(
        f"/v1/lims-runs/{missing}/complete",
        headers=_auth(fresh),
    )
    assert opened.status_code == 403, opened.text
    _assert_catalog_unchanged(db_session, user, catalog, "experiment:publish")


def test_config_editor_cannot_rename_into_workflow_execute(
    client: TestClient, db_session: Session, test_admin_user: User
):
    """POST /workflows/execute/{id} checks rbac.require_workflow_execute."""
    user = _editor(db_session, test_admin_user)
    template = WorkflowTemplate(
        name=f"Empty Flow {uuid4().hex[:8]}",
        description="no steps",
        template_definition={"steps": []},
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add(template)
    db_session.commit()
    before = _login_token(db_session, user)
    blocked = client.post(
        f"/workflows/execute/{template.id}",
        json={},
        headers=_auth(before),
    )
    assert blocked.status_code == 403, blocked.text

    catalog = _catalog(client, before)
    _rename_attack(client, before, catalog, "workflow:execute")

    fresh = _login_token(db_session, user)
    started = client.post(
        f"/workflows/execute/{template.id}",
        json={},
        headers=_auth(fresh),
    )
    assert started.status_code == 403, started.text
    _assert_catalog_unchanged(db_session, user, catalog, "workflow:execute")
    db_session.expire_all()
    assert (
        db_session.query(WorkflowInstance)
        .filter(WorkflowInstance.workflow_template_id == template.id)
        .count()
        == 0
    )
