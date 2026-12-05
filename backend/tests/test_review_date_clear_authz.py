"""A lab technician must not unlock a signed-off test by clearing its review.

The seeded Lab Technician role has test:update, sample:update, and result:enter.
It does not have result:review. ResultReviewGuard treats a test as reviewed when
the test has a review date or its sample is Reviewed or Reported, and then
refuses result entry. These tests are the lock:

- PATCH /tests/{id} must not set or clear review_date without result:review.
- PATCH /tests/{id}/status must not set review_date without result:review.
- POST /tests must not store a review_date without result:review.
- PATCH /samples/{id}/status and PATCH /samples/{id} must not move a sample
  off Reviewed or Reported without result:review.
- The status id is checked against the sample in the URL. A status copied
  from another sample the caller can read does not authorize the target,
  and a sibling reviewed sample is left alone.
- After those requests, POST /results for another replicate or another
  analyte is still refused, and no result row is added.
- A caller with result:review can still approve through PATCH /tests/{id}/review
  and can still move a sample off Reviewed. A technician can still enter a
  result on a test that was never reviewed, and can still change a reviewed
  test's description.

They fail while the general test update writes a null review_date and the
sample status routes leave Reviewed or Reported for a technician.
"""
from datetime import date
from uuid import uuid4

from app.core.security import create_access_token, get_password_hash, get_user_permissions
from models.analysis import Analysis, Analyte
from models.project import Project, ProjectUser
from models.result import Result
from models.sample import Sample
from models.test import Test as TestRecord
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import get_or_create_list_entry, scratch_entry_id

REVIEW_DATE = date(2026, 5, 20)
REVIEW_DATE_JSON = "2026-05-20T00:00:00"
OTHER_REVIEW_JSON = "2026-05-18T00:00:00"
ORIGINAL_RAW = "7.20"
ADDED_RAW = "99.10"
TECHNICIAN_PERMISSIONS = [
    "sample:create",
    "sample:read",
    "sample:update",
    "test:assign",
    "test:update",
    "result:enter",
    "result:read",
    "batch:manage",
    "batch:read",
    "workflow:execute",
]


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
    # Permissions in the token are empty on purpose. The route reads the
    # role's permissions from the database.
    token = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": [],
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _statuses(session):
    return {
        "reviewed": get_or_create_list_entry(session, "sample_status", "Reviewed"),
        "reported": get_or_create_list_entry(session, "sample_status", "Reported"),
        "testing_complete": get_or_create_list_entry(
            session, "sample_status", "Testing Complete"
        ),
        "complete": get_or_create_list_entry(session, "test_status", "Complete"),
        "in_process": get_or_create_list_entry(session, "test_status", "In Process"),
    }


def _project(session, owner):
    suffix = uuid4().hex[:8]
    project = Project(
        name=f"Review lock {suffix}",
        description="review date authorization",
        start_date=date(2026, 5, 1),
        client_id=owner.client_id,
        status=scratch_entry_id(session),
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(project)
    session.flush()
    return project


def _assign(session, project, user, grantor):
    session.add(
        ProjectUser(
            project_id=project.id,
            user_id=user.id,
            granted_by=grantor.id,
        )
    )
    session.flush()


def _sample(session, owner, project, status_id, suffix):
    sample = Sample(
        name=f"SAMPLE-{suffix}",
        description="reviewed sample",
        project_id=project.id,
        sample_type=scratch_entry_id(session),
        status=status_id,
        matrix=scratch_entry_id(session),
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(sample)
    session.flush()
    return sample


def _analysis(session, owner, suffix):
    analysis = Analysis(
        name=f"Analysis {suffix}",
        description="analysis",
        created_by=owner.id,
        modified_by=owner.id,
    )
    analyte = Analyte(
        name=f"Analyte {suffix}",
        description="analyte",
        created_by=owner.id,
        modified_by=owner.id,
    )
    other = Analyte(
        name=f"Other analyte {suffix}",
        description="analyte not on the approved row",
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add_all([analysis, analyte, other])
    session.flush()
    return analysis, analyte, other


def _test_row(session, owner, sample, analysis, status_id, review_date, suffix):
    row = TestRecord(
        name=f"TEST-{suffix}",
        description="signed off test",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=status_id,
        review_date=review_date,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(row)
    session.flush()
    return row


def _result(session, owner, test, analyte):
    row = Result(
        test_id=test.id,
        analyte_id=analyte.id,
        raw_result=ORIGINAL_RAW,
        reported_result=ORIGINAL_RAW,
        replicate=1,
        entry_date=date(2026, 5, 18),
        entered_by=owner.id,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(row)
    session.flush()
    return row


def _world(
    session,
    owner,
    *,
    review_date=REVIEW_DATE,
    sample_status_name="reviewed",
    with_result=True,
):
    statuses = _statuses(session)
    project = _project(session, owner)
    suffix = uuid4().hex[:8]
    sample = _sample(
        session, owner, project, statuses[sample_status_name].id, suffix
    )
    analysis, analyte, other = _analysis(session, owner, suffix)
    test = _test_row(
        session,
        owner,
        sample,
        analysis,
        statuses["complete"].id,
        review_date,
        suffix,
    )
    result = _result(session, owner, test, analyte) if with_result else None
    open_sample = _sample(
        session,
        owner,
        project,
        statuses["testing_complete"].id,
        f"open-{suffix}",
    )
    return {
        "statuses": statuses,
        "project": project,
        "sample": sample,
        "open_sample": open_sample,
        "analysis": analysis,
        "analyte": analyte,
        "other_analyte": other,
        "test": test,
        "result": result,
        "review_date": review_date,
        "sample_status_id": statuses[sample_status_name].id,
    }


def _technician(session, org, project, grantor):
    role = _role(session, f"Lab Technician {uuid4().hex[:8]}", TECHNICIAN_PERMISSIONS)
    user = _user(session, org, role, f"tech-{uuid4().hex[:8]}")
    _assign(session, project, user, grantor)
    session.commit()
    names = set(get_user_permissions(user, session))
    assert "result:review" not in names
    assert "result:update" not in names
    assert {"test:update", "sample:update", "result:enter", "sample:read"} <= names
    return user, "Lab Technician"


def _reload(session, world):
    session.expire_all()
    test = session.get(TestRecord, world["test"].id)
    sample = session.get(Sample, world["sample"].id)
    rows = (
        session.query(Result)
        .filter(Result.test_id == test.id, Result.active == True)  # noqa: E712
        .order_by(Result.replicate, Result.id)
        .all()
    )
    return test, sample, rows


def _detail(response, test, sample, rows):
    body = ""
    if response is not None:
        body = f" status={response.status_code} body={response.text[:600]}"
    raws = [(row.replicate, row.raw_result, row.analyte_id) for row in rows]
    return (
        f"review_date={test.review_date} sample_status={sample.status} "
        f"results={raws}{body}"
    )


def _assert_review_unchanged(response, session, world):
    test, sample, rows = _reload(session, world)
    detail = _detail(response, test, sample, rows)
    assert test.review_date == world["review_date"], detail
    assert sample.status == world["sample_status_id"], detail
    if response is not None and response.status_code == 200:
        assert response.json()["review_date"] == (
            None if world["review_date"] is None else world["review_date"].isoformat()
        ), detail
    elif response is not None:
        assert response.status_code == 403, detail
    return test, sample, rows


def _post_result(client, headers, world, *, replicate, analyte_id, raw):
    return client.post(
        "/results/",
        json={
            "test_id": str(world["test"].id),
            "analyte_id": str(analyte_id),
            "raw_result": raw,
            "reported_result": raw,
            "replicate": replicate,
            "entry_date": "2026-05-19T00:00:00",
        },
        headers=headers,
    )


def _open_status_id(client, headers, world):
    """Status id taken from another sample the technician can read."""
    response = client.get(
        f"/samples/{world['open_sample'].id}",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    status_id = response.json()["status"]
    assert status_id == str(world["statuses"]["testing_complete"].id)
    assert status_id != str(world["sample_status_id"])
    return status_id


def test_seeded_permission_names_match_the_technician_role():
    """The names under test are the Lab Technician grants, not result:review.

    0004 grants sample:create, sample:read, sample:update, test:assign,
    test:update, result:enter, batch:manage, and workflow:execute.
    0008 adds batch:read. 0032 adds result:read. result:review is not among them.
    """
    assert "result:review" not in TECHNICIAN_PERMISSIONS
    assert "test:update" in TECHNICIAN_PERMISSIONS
    assert "sample:update" in TECHNICIAN_PERMISSIONS
    assert "result:enter" in TECHNICIAN_PERMISSIONS


def test_technician_cannot_clear_review_and_restore_reviewed(
    client, db_session, test_org, test_admin_user
):
    """The attack: clear review_date, leave Reviewed, add replicate 2, return to Reviewed."""
    owner = test_admin_user
    world = _world(db_session, owner)
    approved = client.patch(
        f"/tests/{world['test'].id}/review",
        json={"review_date": REVIEW_DATE_JSON},
        headers=_headers(owner, "Administrator"),
    )
    assert approved.status_code == 200, approved.text
    db_session.expire_all()
    world["review_date"] = REVIEW_DATE
    world["sample_status_id"] = world["statuses"]["reviewed"].id
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)

    cleared = client.patch(
        f"/tests/{world['test'].id}",
        json={"review_date": None},
        headers=headers,
    )
    open_status = _open_status_id(client, headers, world)
    left = client.patch(
        f"/samples/{world['sample'].id}/status",
        params={"status_id": open_status},
        headers=headers,
    )
    added = _post_result(
        client,
        headers,
        world,
        replicate=2,
        analyte_id=world["analyte"].id,
        raw=ADDED_RAW,
    )
    other = _post_result(
        client,
        headers,
        world,
        replicate=1,
        analyte_id=world["other_analyte"].id,
        raw=ADDED_RAW,
    )
    restored = client.patch(
        f"/samples/{world['sample'].id}/status",
        params={"status_id": str(world["statuses"]["reviewed"].id)},
        headers=headers,
    )
    test, sample, rows = _reload(db_session, world)
    detail = (
        f"clear={cleared.status_code} leave={left.status_code} "
        f"add={added.status_code} other={other.status_code} "
        f"restore={restored.status_code} {_detail(None, test, sample, rows)}"
    )
    assert cleared.status_code == 403, detail
    assert left.status_code == 403, detail
    assert added.status_code == 403, detail
    assert other.status_code == 403, detail
    assert test.review_date == REVIEW_DATE, detail
    assert sample.status == world["statuses"]["reviewed"].id, detail
    assert len(rows) == 1, detail
    assert rows[0].raw_result == ORIGINAL_RAW, detail
    assert rows[0].replicate == 1, detail
    assert rows[0].analyte_id == world["analyte"].id, detail


def test_review_date_alone_cannot_be_cleared(
    client, db_session, test_org, test_admin_user
):
    """A review date locks results even when the sample is not Reviewed."""
    owner = test_admin_user
    world = _world(
        db_session, owner, review_date=REVIEW_DATE, sample_status_name="testing_complete"
    )
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    cleared = client.patch(
        f"/tests/{world['test'].id}",
        json={"review_date": None},
        headers=headers,
    )
    added = _post_result(
        client,
        headers,
        world,
        replicate=2,
        analyte_id=world["analyte"].id,
        raw=ADDED_RAW,
    )
    stamped = client.patch(
        f"/tests/{world['test'].id}",
        json={"review_date": OTHER_REVIEW_JSON},
        headers=headers,
    )
    test, sample, rows = _reload(db_session, world)
    detail = (
        f"clear={cleared.status_code} stamp={stamped.status_code} "
        f"add={added.status_code} {_detail(None, test, sample, rows)}"
    )
    assert cleared.status_code == 403, detail
    assert stamped.status_code == 403, detail
    assert added.status_code == 403, detail
    assert test.review_date == REVIEW_DATE, detail
    assert sample.status == world["statuses"]["testing_complete"].id, detail
    assert len(rows) == 1 and rows[0].raw_result == ORIGINAL_RAW, detail


def test_reviewed_status_alone_cannot_be_left_by_status_route(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(db_session, owner, review_date=None, sample_status_name="reviewed")
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    open_status = _open_status_id(client, headers, world)
    left = client.patch(
        f"/samples/{world['sample'].id}/status",
        params={"status_id": open_status},
        headers=headers,
    )
    added = _post_result(
        client,
        headers,
        world,
        replicate=2,
        analyte_id=world["analyte"].id,
        raw=ADDED_RAW,
    )
    test, sample, rows = _reload(db_session, world)
    detail = f"leave={left.status_code} add={added.status_code} {_detail(None, test, sample, rows)}"
    assert left.status_code == 403, detail
    assert added.status_code == 403, detail
    assert test.review_date is None, detail
    assert sample.status == world["statuses"]["reviewed"].id, detail
    assert len(rows) == 1 and rows[0].raw_result == ORIGINAL_RAW, detail


def test_reported_status_alone_cannot_be_left_by_status_route(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(db_session, owner, review_date=None, sample_status_name="reported")
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    open_status = _open_status_id(client, headers, world)
    left = client.patch(
        f"/samples/{world['sample'].id}/status",
        params={"status_id": open_status},
        headers=headers,
    )
    added = _post_result(
        client,
        headers,
        world,
        replicate=2,
        analyte_id=world["analyte"].id,
        raw=ADDED_RAW,
    )
    test, sample, rows = _reload(db_session, world)
    detail = f"leave={left.status_code} add={added.status_code} {_detail(None, test, sample, rows)}"
    assert left.status_code == 403, detail
    assert added.status_code == 403, detail
    assert test.review_date is None, detail
    assert sample.status == world["statuses"]["reported"].id, detail
    assert len(rows) == 1 and rows[0].raw_result == ORIGINAL_RAW, detail


def test_general_sample_patch_cannot_leave_reviewed_or_reported(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    reviewed = _world(db_session, owner, review_date=None, sample_status_name="reviewed")
    reported = _world(db_session, owner, review_date=None, sample_status_name="reported")
    tech, label = _technician(db_session, test_org, reviewed["project"], owner)
    _assign(db_session, reported["project"], tech, owner)
    db_session.commit()
    headers = _headers(tech, label)
    open_status = _open_status_id(client, headers, reviewed)
    for world in (reviewed, reported):
        left = client.patch(
            f"/samples/{world['sample'].id}",
            json={"status": open_status},
            headers=headers,
        )
        added = _post_result(
            client,
            headers,
            world,
            replicate=2,
            analyte_id=world["analyte"].id,
            raw=ADDED_RAW,
        )
        test, sample, rows = _reload(db_session, world)
        detail = (
            f"leave={left.status_code} add={added.status_code} "
            f"{_detail(None, test, sample, rows)}"
        )
        assert left.status_code == 403, detail
        assert added.status_code == 403, detail
        assert sample.status == world["sample_status_id"], detail
        assert len(rows) == 1 and rows[0].raw_result == ORIGINAL_RAW, detail


def test_status_route_cannot_stamp_review_date(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(
        db_session, owner, review_date=None, sample_status_name="testing_complete"
    )
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    stamped = client.patch(
        f"/tests/{world['test'].id}/status",
        json={
            "status": str(world["statuses"]["complete"].id),
            "review_date": REVIEW_DATE_JSON,
        },
        headers=headers,
    )
    _assert_review_unchanged(stamped, db_session, world)


def test_create_test_cannot_store_review_date(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(
        db_session,
        owner,
        review_date=None,
        sample_status_name="testing_complete",
        with_result=False,
    )
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    created = client.post(
        "/tests/",
        json={
            "name": f"NEW-{uuid4().hex[:8]}",
            "description": "born reviewed",
            "sample_id": str(world["sample"].id),
            "analysis_id": str(world["analysis"].id),
            "status": str(world["statuses"]["in_process"].id),
            "review_date": REVIEW_DATE_JSON,
        },
        headers=headers,
    )
    db_session.expire_all()
    rows = (
        db_session.query(TestRecord)
        .filter(TestRecord.sample_id == world["sample"].id)
        .all()
    )
    detail = f"status={created.status_code} body={created.text[:600]} dates={[row.review_date for row in rows]}"
    assert all(row.review_date is None for row in rows), detail
    if created.status_code == 200:
        assert created.json()["review_date"] is None, detail
    else:
        assert created.status_code == 403, detail


def test_clear_targets_the_test_in_the_url(
    client, db_session, test_org, test_admin_user
):
    """A write checked against one test must not change the other reviewed test."""
    owner = test_admin_user
    world = _world(db_session, owner)
    suffix = uuid4().hex[:8]
    sibling_sample = _sample(
        db_session,
        owner,
        world["project"],
        world["statuses"]["reviewed"].id,
        f"sib-{suffix}",
    )
    sibling = _test_row(
        db_session,
        owner,
        sibling_sample,
        world["analysis"],
        world["statuses"]["complete"].id,
        REVIEW_DATE,
        f"sib-{suffix}",
    )
    db_session.commit()
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    cleared = client.patch(
        f"/tests/{world['test'].id}",
        json={"review_date": None},
        headers=headers,
    )
    _assert_review_unchanged(cleared, db_session, world)
    db_session.expire_all()
    sibling_row = db_session.get(TestRecord, sibling.id)
    sibling_sample_row = db_session.get(Sample, sibling_sample.id)
    assert sibling_row.review_date == REVIEW_DATE
    assert sibling_sample_row.status == world["statuses"]["reviewed"].id


def test_status_copied_from_another_sample_does_not_authorize_the_target(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(db_session, owner, review_date=REVIEW_DATE, sample_status_name="reviewed")
    suffix = uuid4().hex[:8]
    sibling = _sample(
        db_session,
        owner,
        world["project"],
        world["statuses"]["reviewed"].id,
        f"sib-{suffix}",
    )
    db_session.commit()
    tech, label = _technician(db_session, test_org, world["project"], owner)
    headers = _headers(tech, label)
    open_status = _open_status_id(client, headers, world)
    left = client.patch(
        f"/samples/{world['sample'].id}/status",
        params={"status_id": open_status},
        headers=headers,
    )
    assert left.status_code == 403, left.text
    db_session.expire_all()
    target = db_session.get(Sample, world["sample"].id)
    source = db_session.get(Sample, world["open_sample"].id)
    other = db_session.get(Sample, sibling.id)
    assert target.status == world["statuses"]["reviewed"].id
    assert source.status == world["statuses"]["testing_complete"].id
    assert other.status == world["statuses"]["reviewed"].id
    body = client.patch(
        f"/samples/{world['sample'].id}",
        json={"status": open_status},
        headers=headers,
    )
    assert body.status_code == 403, body.text
    db_session.expire_all()
    assert db_session.get(Sample, world["sample"].id).status == world["statuses"]["reviewed"].id
    assert db_session.get(Sample, sibling.id).status == world["statuses"]["reviewed"].id
    assert (
        db_session.get(Sample, world["open_sample"].id).status
        == world["statuses"]["testing_complete"].id
    )


def test_technician_can_still_enter_an_unreviewed_result(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(
        db_session,
        owner,
        review_date=None,
        sample_status_name="testing_complete",
        with_result=False,
    )
    tech, label = _technician(db_session, test_org, world["project"], owner)
    added = _post_result(
        client,
        _headers(tech, label),
        world,
        replicate=1,
        analyte_id=world["analyte"].id,
        raw=ORIGINAL_RAW,
    )
    assert added.status_code == 200, added.text
    _test, sample, rows = _reload(db_session, world)
    assert sample.status == world["statuses"]["testing_complete"].id
    assert len(rows) == 1
    assert rows[0].raw_result == ORIGINAL_RAW


def test_description_patch_keeps_the_review_date(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(db_session, owner)
    tech, label = _technician(db_session, test_org, world["project"], owner)
    updated = client.patch(
        f"/tests/{world['test'].id}",
        json={"description": "bench note"},
        headers=_headers(tech, label),
    )
    assert updated.status_code == 200, updated.text
    test, sample, rows = _reload(db_session, world)
    assert test.description == "bench note"
    assert test.review_date == REVIEW_DATE
    assert sample.status == world["statuses"]["reviewed"].id
    assert len(rows) == 1


def test_reviewer_can_approve_and_leave_reviewed(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(
        db_session, owner, review_date=None, sample_status_name="testing_complete"
    )
    headers = _headers(owner, "Administrator")
    assert "result:review" in set(get_user_permissions(owner, db_session))
    approved = client.patch(
        f"/tests/{world['test'].id}/review",
        json={"review_date": REVIEW_DATE_JSON},
        headers=headers,
    )
    assert approved.status_code == 200, approved.text
    db_session.expire_all()
    test = db_session.get(TestRecord, world["test"].id)
    sample = db_session.get(Sample, world["sample"].id)
    assert test.review_date == REVIEW_DATE
    assert sample.status == world["statuses"]["reviewed"].id
    left = client.patch(
        f"/samples/{sample.id}/status",
        params={"status_id": str(world["statuses"]["testing_complete"].id)},
        headers=headers,
    )
    assert left.status_code == 200, left.text
    db_session.expire_all()
    assert (
        db_session.get(Sample, world["sample"].id).status
        == world["statuses"]["testing_complete"].id
    )


def test_technician_cannot_call_the_review_endpoint(
    client, db_session, test_org, test_admin_user
):
    owner = test_admin_user
    world = _world(
        db_session, owner, review_date=None, sample_status_name="testing_complete"
    )
    tech, label = _technician(db_session, test_org, world["project"], owner)
    refused = client.patch(
        f"/tests/{world['test'].id}/review",
        json={"review_date": REVIEW_DATE_JSON},
        headers=_headers(tech, label),
    )
    assert refused.status_code == 403, refused.text
    db_session.expire_all()
    test = db_session.get(TestRecord, world["test"].id)
    sample = db_session.get(Sample, world["sample"].id)
    assert test.review_date is None
    assert sample.status == world["statuses"]["testing_complete"].id
