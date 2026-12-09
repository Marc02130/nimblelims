"""Sample-status approval must follow result review.

PATCH /samples/{sample_id} and PATCH /samples/{sample_id}/status both persist
the caller's status id when the caller has sample:update. The seeded Lab
Technician role has sample:update and result:enter, and does not have
result:review (migration 0004). PATCH /tests/{test_id}/review is the route
that requires result:review and moves the sample to Reviewed only after every
active test is Complete.

These tests are the lock for that gap. They fail while a technician can store
Reviewed or Reported, including while a test is still incomplete, and a
sample:read client then reads that status back. ResultReviewGuard treats
Reviewed and Reported as the approved sample state.

The same two handlers are what the MCP update_sample and update_sample_status
tools call. Those tools are not invoked here. ExperimentService only moves a
sample to Available for Testing, and ResultReviewGuard.reopen moves a sample
off Reviewed; neither accepts a caller-chosen Reviewed or Reported id.
"""
from datetime import date
from urllib.parse import quote
from uuid import uuid4

import pytest
from sqlalchemy.orm import joinedload

from app.core.security import create_access_token, get_password_hash, get_user_permissions
from app.services.result_review_guard import ResultReviewGuard
from models.analysis import Analysis
from models.project import Project, ProjectUser
from models.sample import Sample
from models.test import Test as TestRecord
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import get_or_create_list_entry, scratch_entry_id

# Seeded Lab Technician permissions (0004_initial_data.py). result:review is absent.
LAB_TECH_PERMISSIONS = (
    "sample:create",
    "sample:read",
    "sample:update",
    "test:assign",
    "test:update",
    "result:enter",
    "batch:manage",
    "workflow:execute",
)
REVIEWER_PERMISSIONS = LAB_TECH_PERMISSIONS + ("result:review", "sample:read")
PAST_REVIEW = "2026-05-20T12:00:00Z"


def _get_or_create(session, model, name, description):
    obj = session.query(model).filter(model.name == name).one_or_none()
    if obj is None:
        obj = model(name=name, description=description)
        session.add(obj)
        session.flush()
    return obj


def _grant(session, role, perms):
    for perm in perms:
        exists = session.execute(
            role_permissions.select().where(
                role_permissions.c.role_id == role.id,
                role_permissions.c.permission_id == perm.id,
            )
        ).first()
        if not exists:
            session.execute(
                role_permissions.insert().values(
                    role_id=role.id, permission_id=perm.id
                )
            )


def _role(session, name, perm_names):
    role = _get_or_create(session, Role, name, name)
    perms = [_get_or_create(session, Permission, perm, perm) for perm in perm_names]
    _grant(session, role, perms)
    session.flush()
    return role


def _user(session, org, role, username):
    user = User(
        name=username,
        username=username,
        email=f"{username}-{uuid4().hex[:8]}@example.test",
        password_hash=get_password_hash("placeholder-not-a-secret"),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
        password_epoch=0,
    )
    session.add(user)
    session.flush()
    return user


def _headers(user, role_name):
    # The token carries no permissions. The route reads the role from the database.
    token = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": [],
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _assign(session, project, user):
    session.add(
        ProjectUser(
            project_id=project.id,
            user_id=user.id,
            granted_by=user.id,
        )
    )
    session.flush()


def _statuses(session, list_name):
    names = (
        "Received",
        "Testing Complete",
        "Reviewed",
        "Reported",
    )
    return {name: get_or_create_list_entry(session, list_name, name) for name in names}


def _scenario(
    session,
    owner,
    *,
    list_name="sample_status",
    tests="incomplete",
    assigned=True,
):
    """One project sample whose active tests are incomplete unless tests='complete'."""
    suffix = uuid4().hex[:8]
    statuses = _statuses(session, list_name)
    complete = get_or_create_list_entry(session, "test_status", "Complete")
    in_process = get_or_create_list_entry(session, "test_status", "In Process")
    project = Project(
        name=f"Review gate {suffix}",
        description="sample status review authz",
        start_date=date(2026, 5, 1),
        client_id=owner.client_id,
        status=scratch_entry_id(session),
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(project)
    session.flush()
    sample = Sample(
        name=f"SAMPLE-{suffix}",
        description="before",
        project_id=project.id,
        sample_type=scratch_entry_id(session),
        status=statuses["Testing Complete"].id,
        matrix=scratch_entry_id(session),
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(sample)
    session.flush()
    analysis = Analysis(
        name=f"Analysis {suffix}",
        description="analysis",
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(analysis)
    session.flush()
    active_status = complete if tests == "complete" else in_process
    test = TestRecord(
        name=f"Test {suffix}",
        description="active test",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=active_status.id,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(test)
    # An inactive incomplete test must not keep a finished sample from review.
    retired = TestRecord(
        name=f"Retired {suffix}",
        description="inactive test",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=in_process.id,
        active=False,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(retired)
    session.flush()
    if assigned:
        _assign(session, project, owner)
    return {
        "project": project,
        "sample": sample,
        "test": test,
        "statuses": statuses,
        "complete": complete,
        "in_process": in_process,
    }


def _reload_sample(session, sample_id):
    session.expire_all()
    return session.get(Sample, sample_id)


def _reviewed_state(session, user, test_id):
    row = (
        session.query(TestRecord)
        .options(joinedload(TestRecord.sample))
        .filter(TestRecord.id == test_id)
        .one()
    )
    return ResultReviewGuard(session, user).is_reviewed(row)


def _write(api, operation, sample_id, status_id, headers, *, description=None):
    if operation == "body":
        body = {"status": str(status_id)}
        if description is not None:
            body["description"] = description
        return api.patch(f"/samples/{sample_id}", json=body, headers=headers)
    if operation == "status":
        return api.patch(
            f"/samples/{sample_id}/status",
            params={"status_id": str(status_id)},
            headers=headers,
        )
    raise AssertionError(operation)


def _assert_stored(session, sample_id, status_id, description, other_id=None, other_status_id=None):
    stored = _reload_sample(session, sample_id)
    assert stored.status == status_id
    assert stored.description == description
    if other_id is not None:
        other = session.get(Sample, other_id)
        assert other.status == other_status_id
        assert other.description == description


def _assert_not_approved(response, session, world, reader):
    """The write was refused and neither the row nor the review guard moved.

    Expected ids are taken from the list entries, not from the sample object.
    The handler may have mutated that instance before refusing.
    """
    assert response.status_code != 200, response.text
    detail = response.json()["detail"]
    if response.status_code == 403:
        assert "result:review" in str(detail)
    else:
        assert response.status_code == 400, response.text
    _assert_stored(
        session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
    )
    assert _reviewed_state(session, reader, world["test"].id) is False


@pytest.fixture
def tech(db_session, test_org):
    role = _role(db_session, "Lab Technician", LAB_TECH_PERMISSIONS)
    user = _user(db_session, test_org, role, f"tech-{uuid4().hex[:8]}")
    db_session.commit()
    assert "result:review" not in set(get_user_permissions(user, db_session))
    assert "sample:update" in set(get_user_permissions(user, db_session))
    return user


@pytest.fixture
def reviewer(db_session, test_org):
    role = _role(db_session, "Lab Manager", REVIEWER_PERMISSIONS)
    user = _user(db_session, test_org, role, f"reviewer-{uuid4().hex[:8]}")
    db_session.commit()
    assert "result:review" in set(get_user_permissions(user, db_session))
    return user


@pytest.fixture
def reader(db_session, test_org):
    role = _role(db_session, "Client", ("sample:read",))
    user = _user(db_session, test_org, role, f"client-{uuid4().hex[:8]}")
    db_session.commit()
    return user


def test_lab_technician_role_matches_the_seed_and_can_list_statuses(
    client, db_session, tech
):
    """Any signed-in user can read active sample-status entries, including Reviewed."""
    world = _scenario(db_session, tech, list_name="sample_status")
    db_session.commit()
    headers = _headers(tech, "Lab Technician")
    listed = client.get("/lists/sample_status/entries", headers=headers)
    assert listed.status_code == 200, listed.text
    names = {entry["name"]: entry["id"] for entry in listed.json()}
    assert names["Reviewed"] == str(world["statuses"]["Reviewed"].id)
    assert names["Reported"] == str(world["statuses"]["Reported"].id)


@pytest.mark.parametrize("list_name", ["sample_status", "Sample Status"])
@pytest.mark.parametrize("target_name", ["Reviewed", "Reported"])
@pytest.mark.parametrize("operation", ["body", "status"])
def test_lab_tech_cannot_set_approved_status_while_a_test_is_incomplete(
    client, db_session, tech, reader, list_name, target_name, operation
):
    world = _scenario(db_session, tech, list_name=list_name, tests="incomplete")
    _assign(db_session, world["project"], reader)
    db_session.commit()
    headers = _headers(tech, "Lab Technician")
    listed = client.get(
        f"/lists/{quote(list_name)}/entries",
        headers=headers,
    )
    assert listed.status_code == 200, listed.text
    target_id = next(
        entry["id"] for entry in listed.json() if entry["name"] == target_name
    )
    assert target_id == str(world["statuses"][target_name].id)

    response = _write(
        client,
        operation,
        world["sample"].id,
        target_id,
        headers,
        description="smuggled" if operation == "body" else None,
    )
    _assert_not_approved(response, db_session, world, reader)

    viewed = client.get(
        f"/samples/{world['sample'].id}",
        headers=_headers(reader, "Client"),
    )
    assert viewed.status_code == 200, viewed.text
    assert viewed.json()["status"] == str(world["statuses"]["Testing Complete"].id)
    assert viewed.json()["description"] == "before"


@pytest.mark.parametrize("list_name", ["sample_status", "Sample Status"])
@pytest.mark.parametrize("target_name", ["Reviewed", "Reported"])
@pytest.mark.parametrize("operation", ["body", "status"])
def test_lab_tech_cannot_set_approved_status_when_every_test_is_complete(
    client, db_session, tech, reader, list_name, target_name, operation
):
    """Completeness is not a substitute for result:review."""
    world = _scenario(db_session, tech, list_name=list_name, tests="complete")
    db_session.commit()
    response = _write(
        client,
        operation,
        world["sample"].id,
        world["statuses"][target_name].id,
        _headers(tech, "Lab Technician"),
        description="smuggled" if operation == "body" else None,
    )
    assert response.status_code == 403, response.text
    assert "result:review" in str(response.json()["detail"])
    _assert_stored(
        db_session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
    )
    assert _reviewed_state(db_session, reader, world["test"].id) is False


@pytest.mark.parametrize("list_name", ["sample_status", "Sample Status"])
@pytest.mark.parametrize("operation", ["body", "status"])
def test_reviewer_cannot_set_reviewed_while_an_active_test_is_incomplete(
    client, db_session, reviewer, reader, list_name, operation
):
    world = _scenario(db_session, reviewer, list_name=list_name, tests="incomplete")
    other = _scenario(db_session, reviewer, list_name=list_name, tests="complete")
    db_session.commit()
    response = _write(
        client,
        operation,
        world["sample"].id,
        world["statuses"]["Reviewed"].id,
        _headers(reviewer, "Lab Manager"),
        description="smuggled" if operation == "body" else None,
    )
    assert response.status_code == 400, response.text
    _assert_stored(
        db_session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
        other["sample"].id,
        other["statuses"]["Testing Complete"].id,
    )
    assert _reviewed_state(db_session, reader, world["test"].id) is False
    assert _reviewed_state(db_session, reader, other["test"].id) is False


@pytest.mark.parametrize("operation", ["body", "status"])
def test_reviewer_sets_reviewed_only_when_every_active_test_is_complete(
    client, db_session, reviewer, reader, operation
):
    world = _scenario(db_session, reviewer, tests="complete")
    _assign(db_session, world["project"], reader)
    db_session.commit()
    reviewed_id = world["statuses"]["Reviewed"].id
    response = _write(
        client,
        operation,
        world["sample"].id,
        reviewed_id,
        _headers(reviewer, "Lab Manager"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == str(reviewed_id)
    _assert_stored(db_session, world["sample"].id, reviewed_id, "before")
    assert _reviewed_state(db_session, reader, world["test"].id) is True
    viewed = client.get(
        f"/samples/{world['sample'].id}",
        headers=_headers(reader, "Client"),
    )
    assert viewed.status_code == 200, viewed.text
    assert viewed.json()["status"] == str(reviewed_id)


@pytest.mark.parametrize("operation", ["body", "status"])
def test_reviewer_with_result_review_can_set_reported(
    client, db_session, reviewer, operation
):
    """Reported requires result:review. The completeness rule is for Reviewed."""
    world = _scenario(db_session, reviewer, tests="incomplete")
    db_session.commit()
    reported_id = world["statuses"]["Reported"].id
    response = _write(
        client,
        operation,
        world["sample"].id,
        reported_id,
        _headers(reviewer, "Lab Manager"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == str(reported_id)
    _assert_stored(db_session, world["sample"].id, reported_id, "before")
    assert _reviewed_state(db_session, reviewer, world["test"].id) is True


@pytest.mark.parametrize("operation", ["body", "status"])
def test_status_outside_the_sample_status_list_is_rejected(
    client, db_session, reviewer, tech, operation
):
    world = _scenario(db_session, reviewer, tests="complete")
    foreign_id = scratch_entry_id(db_session)
    _assign(db_session, world["project"], tech)
    db_session.commit()
    for user, role_name in ((tech, "Lab Technician"), (reviewer, "Lab Manager")):
        response = _write(
            client,
            operation,
            world["sample"].id,
            foreign_id,
            _headers(user, role_name),
            description="smuggled" if operation == "body" else None,
        )
        assert response.status_code == 400, response.text
        _assert_stored(
            db_session,
            world["sample"].id,
            world["statuses"]["Testing Complete"].id,
            "before",
        )


@pytest.mark.parametrize("operation", ["body", "status"])
def test_inactive_sample_status_entry_is_rejected(
    client, db_session, reviewer, operation
):
    world = _scenario(db_session, reviewer, tests="complete")
    world["statuses"]["Reviewed"].active = False
    db_session.commit()
    response = _write(
        client,
        operation,
        world["sample"].id,
        world["statuses"]["Reviewed"].id,
        _headers(reviewer, "Lab Manager"),
        description="smuggled" if operation == "body" else None,
    )
    assert response.status_code == 400, response.text
    _assert_stored(
        db_session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
    )
    assert _reviewed_state(db_session, reviewer, world["test"].id) is False


def test_lab_tech_can_still_move_a_sample_to_testing_complete(
    client, db_session, tech, reader
):
    """sample:update still changes statuses that are not an approval."""
    world = _scenario(db_session, tech, tests="incomplete")
    received = world["statuses"]["Received"]
    sample = world["sample"]
    sample.status = received.id
    _assign(db_session, world["project"], reader)
    db_session.commit()
    target = world["statuses"]["Testing Complete"].id
    response = _write(
        client,
        "body",
        sample.id,
        target,
        _headers(tech, "Lab Technician"),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == str(target)
    _assert_stored(db_session, sample.id, target, "before")
    viewed = client.get(f"/samples/{sample.id}", headers=_headers(reader, "Client"))
    assert viewed.status_code == 200, viewed.text
    assert viewed.json()["status"] == str(target)


def test_review_route_still_rejects_a_lab_tech(client, db_session, tech):
    world = _scenario(db_session, tech, tests="complete")
    db_session.commit()
    response = client.patch(
        f"/tests/{world['test'].id}/review",
        json={"review_date": PAST_REVIEW},
        headers=_headers(tech, "Lab Technician"),
    )
    assert response.status_code == 403, response.text
    assert "result:review" in str(response.json()["detail"])
    _assert_stored(
        db_session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
    )


def test_sample_update_is_still_required(client, db_session, test_org):
    role = _role(db_session, "Lab Technician", ("sample:read", "result:review"))
    limited = _user(db_session, test_org, role, f"limited-{uuid4().hex[:8]}")
    world = _scenario(db_session, limited, tests="complete")
    db_session.commit()
    response = _write(
        client,
        "status",
        world["sample"].id,
        world["statuses"]["Reviewed"].id,
        _headers(limited, "Lab Technician"),
    )
    assert response.status_code == 403, response.text
    assert "sample:update" in str(response.json()["detail"])
    _assert_stored(
        db_session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
    )


def test_same_client_lab_tech_without_project_assignment_cannot_approve_on_the_body(
    client, db_session, test_org, tech
):
    """PATCH /samples/{id} allows the sample's client, not only project_users."""
    world = _scenario(db_session, tech, tests="incomplete", assigned=False)
    assert world["project"].client_id == test_org.id
    db_session.commit()
    response = _write(
        client,
        "body",
        world["sample"].id,
        world["statuses"]["Reviewed"].id,
        _headers(tech, "Lab Technician"),
        description="smuggled",
    )
    _assert_not_approved(response, db_session, world, tech)


def test_unassigned_lab_tech_status_endpoint_does_not_write(
    client, db_session, tech
):
    """The status route already stops at project access. The row must stay put."""
    world = _scenario(db_session, tech, tests="incomplete", assigned=False)
    db_session.commit()
    response = _write(
        client,
        "status",
        world["sample"].id,
        world["statuses"]["Reviewed"].id,
        _headers(tech, "Lab Technician"),
    )
    assert response.status_code == 403, response.text
    _assert_stored(
        db_session,
        world["sample"].id,
        world["statuses"]["Testing Complete"].id,
        "before",
    )
