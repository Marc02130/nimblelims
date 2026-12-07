"""Inactive and soft-deleted permissions must not authorize requests.

Deleting a permission, or PATCHing active to false, only clears the active
flag. The role-permission link stays, and the role permission screen hides
the row. Signed-in calls still load the permission name and allow the action.

These tests fail while that load ignores the active flag. They pass when a
request's permission names, and the helper that lists the names a role holds,
skip inactive rows (or the link is gone before the check).

Covered product paths:

- rbac.require_permission: POST /clients (config:edit), DELETE /users/{id}
  (user:manage), PATCH /tests/{id}/review (result:review)
- rbac.require_any_permission: GET /permissions
- rbac.require_all_permissions: the dependency itself (no router mounts it)
- security.require_permission: GET /v1/lims-runs/{id}/value-choices
  (experiment:publish)
- ResultReviewGuard, which re-reads permissions for a reviewed result write
- get_user_permissions, including the list returned by GET /auth/me
- role_permission_names

configuring_agent_apply._permission_names already filters Permission.active
and is not part of this bug. Routers that inline ``name in get_user_permissions``
use the same helper these tests call.
"""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.core.rbac import SYSTEM_CLIENT_ID, require_all_permissions, role_permission_names
from app.core.security import get_password_hash, get_user_permissions
from models.analysis import Analyte, Analysis
from models.client import Client
from models.flexible_experiment import LimsRun
from models.project import Project, ProjectUser
from models.result import Result
from models.sample import Sample
from models.test import Test as LabTest
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import get_or_create_list_entry, scratch_entry_id
from tests.conftest import _get_or_create, _grant

# Not a deployed credential. Login needs a value; this is an obvious placeholder.
PLACEHOLDER_PASSWORD = "placeholder-not-a-secret"


def _system(db_session) -> Client:
    org = db_session.query(Client).filter(Client.id == SYSTEM_CLIENT_ID).one_or_none()
    if org is None:
        org = Client(
            id=SYSTEM_CLIENT_ID,
            name="System",
            description="System client",
            billing_info={},
            active=True,
        )
        db_session.add(org)
        db_session.flush()
    return org


def _role(db_session, name: str, permission_names) -> Role:
    role = _get_or_create(db_session, Role, name, name)
    perms = [_get_or_create(db_session, Permission, perm, perm) for perm in permission_names]
    _grant(db_session, role, perms)
    return role


def _person(db_session, client_id, role: Role, username: str) -> User:
    user = User(
        name=f"{username}-{uuid4().hex[:8]}",
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=client_id,
        must_change_password=False,
        active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _login(client, username: str):
    response = client.post(
        "/auth/login",
        json={"username": username, "password": PLACEHOLDER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return set(body["permissions"]), {"Authorization": f"Bearer {body['access_token']}"}


def _permission(db_session, name: str) -> Permission:
    return db_session.query(Permission).filter(Permission.name == name).one()


def _turn_off(client, db_session, admin_headers, name: str, *, delete: bool) -> Permission:
    """Use the product's own permission API. The link is left for the later call."""
    perm = _permission(db_session, name)
    if delete:
        response = client.delete(f"/permissions/{perm.id}", headers=admin_headers)
        assert response.status_code == 204, response.text
    else:
        response = client.patch(
            f"/permissions/{perm.id}",
            json={"active": False},
            headers=admin_headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["active"] is False
    db_session.expire_all()
    stored = _permission(db_session, name)
    assert stored.active is False
    return stored


def _displayed_names(client, headers, role_id) -> set:
    response = client.get(f"/roles/{role_id}/permissions", headers=headers)
    assert response.status_code == 200, response.text
    return {row["name"] for row in response.json()}


def _catalog_names(client, headers) -> set:
    response = client.get("/permissions", headers=headers)
    assert response.status_code == 200, response.text
    return {row["name"] for row in response.json()}


def test_soft_deleted_config_edit_cannot_create_a_client(client, db_session):
    """Administrator soft-deletes config:edit; the delegate's next create must not land."""
    suffix = uuid4().hex[:8]
    org = _system(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit"])
    delegate_role = _role(
        db_session,
        f"Config delegate {suffix}",
        ["config:edit", "sample:read"],
    )
    admin = _person(db_session, org.id, admin_role, f"admin-{suffix}")
    delegate = _person(db_session, org.id, delegate_role, f"delegate-{suffix}")

    status_id = scratch_entry_id(db_session)
    project = Project(
        name=f"Config project {suffix}",
        description="Project the delegate can still read",
        start_date=date(2024, 1, 1),
        client_id=org.id,
        status=status_id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add(project)
    db_session.flush()
    sample = Sample(
        name=f"Config sample {suffix}",
        description="Readable with sample:read",
        sample_type=status_id,
        status=status_id,
        matrix=status_id,
        project_id=project.id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add(sample)
    db_session.flush()
    db_session.add(ProjectUser(project_id=project.id, user_id=delegate.id, granted_by=admin.id))
    db_session.commit()

    _, admin_headers = _login(client, admin.username)
    granted, delegate_headers = _login(client, delegate.username)
    assert "config:edit" in granted
    assert "sample:read" in granted

    allowed_name = f"Allowed Client {suffix}"
    created = client.post(
        "/clients",
        headers=delegate_headers,
        json={"name": allowed_name, "description": "created while config:edit was active"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["name"] == allowed_name

    _turn_off(client, db_session, admin_headers, "config:edit", delete=True)
    assert "config:edit" not in _catalog_names(client, admin_headers)
    assert "config:edit" not in _displayed_names(client, admin_headers, delegate.role_id)
    assert "sample:read" in _displayed_names(client, admin_headers, delegate.role_id)

    revoked_name = f"Revoked Client {suffix}"
    denied = client.post(
        "/clients",
        headers=delegate_headers,
        json={"name": revoked_name, "description": "must not be created"},
    )
    db_session.expire_all()
    assert denied.status_code == 403, denied.text
    assert db_session.query(Client).filter(Client.name == revoked_name).count() == 0
    assert db_session.query(Client).filter(Client.name == allowed_name).count() == 1

    me = client.get("/auth/me", headers=delegate_headers)
    assert me.status_code == 200, me.text
    still_held = set(me.json()["permissions"])
    assert "config:edit" not in still_held
    assert "sample:read" in still_held
    assert "config:edit" not in set(get_user_permissions(delegate, db_session))

    readable = client.get(f"/samples/{sample.id}", headers=delegate_headers)
    assert readable.status_code == 200, readable.text
    assert readable.json()["id"] == str(sample.id)


def test_inactive_user_manage_cannot_deactivate_an_account(client, db_session):
    """PATCH active=false on user:manage must stop account administration."""
    suffix = uuid4().hex[:8]
    org = _system(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit"])
    delegate_role = _role(
        db_session,
        f"User admin delegate {suffix}",
        ["user:manage", "sample:read"],
    )
    reader_role = _role(db_session, f"Portal reader {suffix}", ["sample:read"])
    admin = _person(db_session, org.id, admin_role, f"admin-{suffix}")
    delegate = _person(db_session, org.id, delegate_role, f"delegate-{suffix}")
    disposable = _person(db_session, org.id, reader_role, f"disposable-{suffix}")
    survivor = _person(db_session, org.id, reader_role, f"survivor-{suffix}")
    db_session.commit()

    _, admin_headers = _login(client, admin.username)
    _, delegate_headers = _login(client, delegate.username)

    removed = client.delete(f"/users/{disposable.id}", headers=delegate_headers)
    assert removed.status_code == 204, removed.text
    db_session.expire_all()
    assert db_session.query(User).filter(User.id == disposable.id).one().active is False

    _turn_off(client, db_session, admin_headers, "user:manage", delete=False)
    assert "user:manage" not in _displayed_names(client, admin_headers, delegate.role_id)

    denied = client.delete(f"/users/{survivor.id}", headers=delegate_headers)
    db_session.expire_all()
    survivor_row = db_session.query(User).filter(User.id == survivor.id).one()
    assert denied.status_code == 403, denied.text
    assert survivor_row.active is True
    assert survivor_row.id == survivor.id
    assert "user:manage" not in role_permission_names(db_session, delegate.role_id)
    assert "sample:read" in role_permission_names(db_session, delegate.role_id)
    assert "user:manage" not in set(get_user_permissions(delegate, db_session))


def test_inactive_result_review_cannot_approve_a_test(client, db_session):
    """A reviewer whose result:review flag was turned off must not approve a test."""
    suffix = uuid4().hex[:8]
    org = _system(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit", "result:review"])
    reviewer_role = _role(
        db_session,
        f"Result reviewer {suffix}",
        ["result:review", "sample:read"],
    )
    admin = _person(db_session, org.id, admin_role, f"admin-{suffix}")
    reviewer = _person(db_session, org.id, reviewer_role, f"reviewer-{suffix}")
    status_id = scratch_entry_id(db_session)
    project = Project(
        name=f"Review project {suffix}",
        description="Same client as the reviewer",
        start_date=date(2024, 1, 1),
        client_id=org.id,
        status=status_id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add(project)
    db_session.flush()
    sample = Sample(
        name=f"Review sample {suffix}",
        description="Sample under review",
        sample_type=status_id,
        status=status_id,
        matrix=status_id,
        project_id=project.id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    analysis = Analysis(
        name=f"Review analysis {suffix}",
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add_all([sample, analysis])
    db_session.flush()
    db_session.add(ProjectUser(project_id=project.id, user_id=reviewer.id, granted_by=admin.id))
    in_process = get_or_create_list_entry(db_session, "test_status", "In Process")
    get_or_create_list_entry(db_session, "test_status", "Complete")
    approved = LabTest(
        name=f"Approved test {suffix}",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=in_process.id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    sealed = LabTest(
        name=f"Sealed test {suffix}",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=in_process.id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add_all([approved, sealed])
    db_session.commit()

    _, admin_headers = _login(client, admin.username)
    _, reviewer_headers = _login(client, reviewer.username)
    review_body = {
        "review_date": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        "notes": "approved while result:review was active",
    }
    allowed = client.patch(
        f"/tests/{approved.id}/review",
        headers=reviewer_headers,
        json=review_body,
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["id"] == str(approved.id)
    assert allowed.json()["review_date"] is not None

    _turn_off(client, db_session, admin_headers, "result:review", delete=False)
    assert "result:review" not in _displayed_names(client, admin_headers, reviewer.role_id)

    denied = client.patch(
        f"/tests/{sealed.id}/review",
        headers=reviewer_headers,
        json={
            "review_date": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            "notes": "must not approve",
        },
    )
    db_session.expire_all()
    sealed_row = db_session.query(LabTest).filter(LabTest.id == sealed.id).one()
    assert denied.status_code == 403, denied.text
    assert sealed_row.review_date is None
    assert sealed_row.status == in_process.id
    assert sealed_row.id == sealed.id


def test_inactive_result_review_cannot_change_a_reviewed_result(client, db_session):
    """result:update stays active. The reviewed-result write still needs result:review."""
    suffix = uuid4().hex[:8]
    org = _system(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit"])
    editor_role = _role(
        db_session,
        f"Reviewed editor {suffix}",
        ["result:update", "result:review", "result:read"],
    )
    admin = _person(db_session, org.id, admin_role, f"admin-{suffix}")
    editor = _person(db_session, org.id, editor_role, f"editor-{suffix}")
    status_id = scratch_entry_id(db_session)
    project = Project(
        name=f"Reviewed project {suffix}",
        description="Project for a reviewed result",
        start_date=date(2024, 1, 1),
        client_id=org.id,
        status=status_id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add(project)
    db_session.flush()
    sample = Sample(
        name=f"Reviewed sample {suffix}",
        description="Sample with a reviewed test",
        sample_type=status_id,
        status=status_id,
        matrix=status_id,
        project_id=project.id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    analysis = Analysis(
        name=f"Reviewed analysis {suffix}",
        created_by=admin.id,
        modified_by=admin.id,
    )
    analyte = Analyte(
        name=f"Reviewed analyte {suffix}",
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add_all([sample, analysis, analyte])
    db_session.flush()
    db_session.add(ProjectUser(project_id=project.id, user_id=editor.id, granted_by=admin.id))
    # Results are entered on a LIMS run. The run is only so the review lock
    # is what this request hits.
    run = LimsRun(
        name=f"Reviewed run {suffix}",
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add(run)
    db_session.flush()
    lab_test = LabTest(
        name=f"Reviewed test {suffix}",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=status_id,
        review_date=datetime(2024, 6, 2, tzinfo=timezone.utc),
        lims_run_id=run.id,
        created_by=admin.id,
        modified_by=admin.id,
    )
    db_session.add(lab_test)
    db_session.flush()
    result = Result(
        test_id=lab_test.id,
        analyte_id=analyte.id,
        raw_result="baseline",
        reported_result="baseline",
        entry_date=date(2024, 6, 1),
        entered_by=editor.id,
        created_by=editor.id,
        modified_by=editor.id,
        replicate=1,
    )
    db_session.add(result)
    db_session.commit()

    _, admin_headers = _login(client, admin.username)
    _, editor_headers = _login(client, editor.username)

    allowed = client.patch(
        f"/results/{result.id}",
        headers=editor_headers,
        json={"raw_result": "while-active"},
    )
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["id"] == str(result.id)
    assert allowed.json()["raw_result"] == "while-active"

    db_session.expire_all()
    lab_test = db_session.query(LabTest).filter(LabTest.id == lab_test.id).one()
    result = db_session.query(Result).filter(Result.id == result.id).one()
    lab_test.review_date = datetime(2024, 6, 2, tzinfo=timezone.utc)
    result.raw_result = "baseline"
    result.reported_result = "baseline"
    db_session.commit()

    _turn_off(client, db_session, admin_headers, "result:review", delete=False)

    denied = client.patch(
        f"/results/{result.id}",
        headers=editor_headers,
        json={"raw_result": "smuggled"},
    )
    db_session.expire_all()
    stored = db_session.query(Result).filter(Result.id == result.id).one()
    reviewed = db_session.query(LabTest).filter(LabTest.id == lab_test.id).one()
    held = set(get_user_permissions(editor, db_session))
    assert denied.status_code == 403, denied.text
    assert stored.raw_result == "baseline"
    assert stored.reported_result == "baseline"
    assert stored.id == result.id
    assert reviewed.review_date is not None
    assert reviewed.id == lab_test.id
    assert "result:update" in held
    assert "result:review" not in held


def test_inactive_experiment_publish_cannot_pass_security_require_permission(client, db_session):
    """security.require_permission is a second factory over the same name load."""
    suffix = uuid4().hex[:8]
    org = _system(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit"])
    publisher_role = _role(
        db_session,
        f"Publisher {suffix}",
        ["experiment:publish", "sample:read"],
    )
    admin = _person(db_session, org.id, admin_role, f"admin-{suffix}")
    publisher = _person(db_session, org.id, publisher_role, f"publisher-{suffix}")
    db_session.commit()

    _, admin_headers = _login(client, admin.username)
    granted, publisher_headers = _login(client, publisher.username)
    assert "experiment:publish" in granted

    _turn_off(client, db_session, admin_headers, "experiment:publish", delete=False)

    missing_run = uuid4()
    denied = client.get(
        f"/v1/lims-runs/{missing_run}/value-choices",
        headers=publisher_headers,
    )
    assert denied.status_code == 403, denied.text
    assert "experiment:publish" in denied.json()["detail"]
    assert str(missing_run) not in denied.text
    assert "experiment:publish" not in role_permission_names(db_session, publisher.role_id)


def test_require_any_and_require_all_skip_inactive_permissions(client, db_session):
    """Any-of and all-of checks use the same name load as require_permission."""
    suffix = uuid4().hex[:8]
    org = _system(db_session)
    admin_role = _role(db_session, "Administrator", ["user:manage", "config:edit"])
    delegate_role = _role(
        db_session,
        f"Catalog reader {suffix}",
        ["user:manage", "config:edit", "sample:read"],
    )
    admin = _person(db_session, org.id, admin_role, f"admin-{suffix}")
    delegate = _person(db_session, org.id, delegate_role, f"delegate-{suffix}")
    db_session.commit()

    _, admin_headers = _login(client, admin.username)
    _, delegate_headers = _login(client, delegate.username)
    assert client.get("/permissions", headers=delegate_headers).status_code == 200

    _turn_off(client, db_session, admin_headers, "user:manage", delete=False)
    still_open = client.get("/permissions", headers=delegate_headers)
    assert still_open.status_code == 200, still_open.text
    assert "config:edit" in {row["name"] for row in still_open.json()}

    _turn_off(client, db_session, admin_headers, "config:edit", delete=True)
    denied = client.get("/permissions", headers=delegate_headers)
    assert denied.status_code == 403, denied.text
    assert "sample:read" not in denied.text
    assert "user:manage" not in role_permission_names(db_session, delegate.role_id)
    assert "config:edit" not in role_permission_names(db_session, delegate.role_id)
    assert "sample:read" in role_permission_names(db_session, delegate.role_id)

    db_session.expire_all()
    delegate = db_session.query(User).filter(User.id == delegate.id).one()
    all_of = require_all_permissions(["sample:read", "config:edit"])
    with pytest.raises(HTTPException) as refused:
        all_of(current_user=delegate, db=db_session)
    assert refused.value.status_code == 403
    assert "config:edit" in refused.value.detail

    only_active = require_all_permissions(["sample:read"])
    assert only_active(current_user=delegate, db=db_session).id == delegate.id
