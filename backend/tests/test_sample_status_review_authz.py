"""Authorization for sample status writes that mean the sample was reviewed.

The seeded Lab Technician role has sample:update and result:enter, and does
not have result:review. The seeded lab-tech user belongs to the system client,
so project access allows the update. PATCH /samples/{id} and
PATCH /samples/{id}/status then store any active list entry, including
Reviewed and Reported, without result:review and without every test being
complete.

The review route is the path that requires result:review and sets Reviewed
only when every active test is Complete. A client with sample:read reads the
stored status back. These tests are the lock:

- A caller without result:review cannot set Reviewed or Reported.
- Reviewed also requires every active test to be Complete, decided on the
  sample in the URL, on the tests that exist at the write.
- Reported requires result:review and does not require every test to be complete.
- Both writes accept an active entry from the sample status list only
  (list name sample_status or Sample Status).
- A non-approval status, and a description edit, still succeed for a technician.
- A refusal leaves the sample row as it was, including description and modified_by.
- Reloading the sample, or counting tests once and then writing, is not enough:
  an incomplete test inserted after the first tests read must still block Reviewed.

They fail while those two handlers store the caller's status id.
"""
from datetime import date, datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, text

from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import create_access_token, get_password_hash, get_user_permissions
from models.analysis import Analysis
from models.client import Client
from models.list import ListEntry
from models.project import Project, ProjectUser
from models.sample import Sample
from models.test import Test as TestRecord
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import get_or_create_list_entry, scratch_entry_id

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
REVIEWER_PERMISSIONS = LAB_TECH_PERMISSIONS + ("result:review",)
CLIENT_PERMISSIONS = ("sample:read", "result:read")
APPROVAL_STATUSES = ("Reviewed", "Reported")
SAMPLE_STATUS_LISTS = ("sample_status", "Sample Status")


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


def _user(session, client_id, role, username):
    user = User(
        name=username,
        username=username,
        email=f"{username}-{uuid4().hex[:8]}@example.test",
        password_hash=get_password_hash("placeholder-not-a-secret"),
        role_id=role.id,
        client_id=client_id,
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


def _system_client(session):
    row = session.get(Client, SYSTEM_CLIENT_ID)
    if row is None:
        row = Client(
            id=SYSTEM_CLIENT_ID,
            name="System",
            description="System client for admin users",
            billing_info={},
        )
        session.add(row)
        session.flush()
    return row


def _assign(session, project, user, grantor):
    session.add(
        ProjectUser(
            project_id=project.id,
            user_id=user.id,
            granted_by=grantor.id,
        )
    )
    session.flush()


def _add_test(session, sample, analysis, status_entry, actor, *, active=True, name=None):
    row = TestRecord(
        name=name or f"TEST-{uuid4().hex[:8]}",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=status_entry.id,
        active=active,
        created_by=actor.id,
        modified_by=actor.id,
    )
    session.add(row)
    session.flush()
    return row


def _world(session, *, tests_complete=False, extra_incomplete=True, inactive_incomplete=False):
    """System-client lab users, a sponsor who can read, and one sample."""
    suffix = uuid4().hex[:8]
    system = _system_client(session)
    sponsor = Client(
        name=f"Sponsor {suffix}",
        description="sponsoring client",
        billing_info={},
    )
    session.add(sponsor)
    session.flush()

    technician_role = _role(session, "Lab Technician", LAB_TECH_PERMISSIONS)
    reviewer_role = _role(session, "Lab Manager", REVIEWER_PERMISSIONS)
    client_role = _role(session, "Client", CLIENT_PERMISSIONS)
    technician = _user(session, system.id, technician_role, f"tech-{suffix}")
    reviewer = _user(session, system.id, reviewer_role, f"reviewer-{suffix}")
    reader = _user(session, sponsor.id, client_role, f"reader-{suffix}")

    received = get_or_create_list_entry(session, "sample_status", "Received")
    testing_complete = get_or_create_list_entry(session, "sample_status", "Testing Complete")
    reviewed = get_or_create_list_entry(session, "sample_status", "Reviewed")
    reported = get_or_create_list_entry(session, "sample_status", "Reported")
    legacy_received = get_or_create_list_entry(session, "Sample Status", "Logged")
    complete = get_or_create_list_entry(session, "test_status", "Complete")
    in_process = get_or_create_list_entry(session, "test_status", "In Process")
    other_list_entry = get_or_create_list_entry(session, "test_status", f"Not a sample status {suffix}")
    inactive_status = ListEntry(
        list_id=received.list_id,
        name=f"Inactive status {suffix}",
        description="inactive sample status",
        active=False,
    )
    session.add(inactive_status)
    session.flush()

    project = Project(
        name=f"Review authz {suffix}",
        description="sample status review authz",
        start_date=date(2026, 5, 1),
        client_id=sponsor.id,
        status=scratch_entry_id(session),
        created_by=reviewer.id,
        modified_by=reviewer.id,
    )
    session.add(project)
    session.flush()
    _assign(session, project, technician, reviewer)
    _assign(session, project, reviewer, reviewer)

    analysis = Analysis(
        name=f"Analysis {suffix}",
        created_by=reviewer.id,
        modified_by=reviewer.id,
    )
    session.add(analysis)
    session.flush()

    sample_type = scratch_entry_id(session)
    sample = Sample(
        name=f"SAMPLE-{suffix}",
        description="original description",
        project_id=project.id,
        sample_type=sample_type,
        status=received.id,
        matrix=sample_type,
        created_by=technician.id,
        modified_by=technician.id,
    )
    session.add(sample)
    session.flush()

    sibling = Sample(
        name=f"SIBLING-{suffix}",
        description="sibling description",
        project_id=project.id,
        sample_type=sample_type,
        status=testing_complete.id,
        matrix=sample_type,
        created_by=technician.id,
        modified_by=technician.id,
    )
    session.add(sibling)
    session.flush()

    if tests_complete or extra_incomplete or inactive_incomplete:
        _add_test(session, sample, analysis, complete if tests_complete else in_process, technician)
    if tests_complete and extra_incomplete:
        _add_test(session, sample, analysis, in_process, technician)
    if inactive_incomplete:
        _add_test(
            session,
            sample,
            analysis,
            in_process,
            technician,
            active=False,
            name=f"INACTIVE-{suffix}",
        )
    _add_test(session, sibling, analysis, complete, technician, name=f"SIB-{suffix}")

    session.commit()
    return {
        "technician": technician,
        "reviewer": reviewer,
        "reader": reader,
        "technician_headers": _headers(technician, "Lab Technician"),
        "reviewer_headers": _headers(reviewer, "Lab Manager"),
        "reader_headers": _headers(reader, "Client"),
        "sample": sample,
        "sibling": sibling,
        "analysis": analysis,
        "received": received,
        "testing_complete": testing_complete,
        "reviewed": reviewed,
        "reported": reported,
        "legacy_received": legacy_received,
        "complete": complete,
        "in_process": in_process,
        "other_list_entry": other_list_entry,
        "inactive_status": inactive_status,
        "actor": technician,
    }


def _status_of(session, sample_id):
    session.expire_all()
    row = session.execute(
        text(
            "SELECT status, description, modified_by FROM samples WHERE id = :id"
        ),
        {"id": sample_id},
    ).one()
    return row.status, row.description, row.modified_by


def _assert_unchanged(session, sample, sibling):
    status_id, description, modified_by = _status_of(session, sample.id)
    assert status_id == sample.status
    assert description == sample.description
    assert modified_by == sample.modified_by
    sibling_status, sibling_description, sibling_modified_by = _status_of(session, sibling.id)
    assert sibling_status == sibling.status
    assert sibling_description == sibling.description
    assert sibling_modified_by == sibling.modified_by


def _patch(client, headers, sample_id, status_id, *, via, description=None):
    if via == "body":
        body = {"status": str(status_id)}
        if description is not None:
            body["description"] = description
        return client.patch(
            f"/samples/{sample_id}",
            json=body,
            headers=headers,
        )
    return client.patch(
        f"/samples/{sample_id}/status",
        params={"status_id": str(status_id)},
        headers=headers,
    )


def _listed_status_id(client, headers, name):
    response = client.get("/lists/sample_status/entries", headers=headers)
    assert response.status_code == 200, response.text
    matches = [row for row in response.json() if row["name"] == name]
    assert matches, response.text
    return UUID(matches[0]["id"])


@pytest.mark.parametrize("via", ["body", "status"])
@pytest.mark.parametrize("approval_name", APPROVAL_STATUSES)
def test_technician_cannot_set_approval_status_while_tests_are_incomplete(
    client, db_session, via, approval_name
):
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    perms = set(get_user_permissions(world["technician"], db_session))
    assert "sample:update" in perms
    assert "result:enter" in perms
    assert "result:review" not in perms

    status_id = _listed_status_id(client, world["technician_headers"], approval_name)
    response = _patch(
        client,
        world["technician_headers"],
        world["sample"].id,
        status_id,
        via=via,
        description="forged approval",
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])

    visible = client.get(
        f"/samples/{world['sample'].id}",
        headers=world["reader_headers"],
    )
    assert visible.status_code == 200, visible.text
    assert visible.json()["status"] == str(world["sample"].status)
    assert visible.json()["description"] == "original description"


@pytest.mark.parametrize("via", ["body", "status"])
@pytest.mark.parametrize("approval_name", APPROVAL_STATUSES)
def test_technician_cannot_set_approval_status_when_every_test_is_complete(
    client, db_session, via, approval_name
):
    world = _world(db_session, tests_complete=True, extra_incomplete=False)
    response = _patch(
        client,
        world["technician_headers"],
        world["sample"].id,
        world[approval_name.lower()].id,
        via=via,
        description="forged approval",
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])


@pytest.mark.parametrize("via", ["body", "status"])
def test_technician_cannot_set_reviewed_when_the_sample_has_no_tests(client, db_session, via):
    world = _world(db_session, tests_complete=False, extra_incomplete=False)
    response = _patch(
        client,
        world["technician_headers"],
        world["sample"].id,
        world["reviewed"].id,
        via=via,
        description="forged approval",
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])


@pytest.mark.parametrize("via", ["body", "status"])
def test_reviewer_cannot_set_reviewed_while_an_active_test_is_incomplete(
    client, db_session, via
):
    world = _world(db_session, tests_complete=True, extra_incomplete=True)
    perms = set(get_user_permissions(world["reviewer"], db_session))
    assert "result:review" in perms
    assert "sample:update" in perms

    response = _patch(
        client,
        world["reviewer_headers"],
        world["sample"].id,
        world["reviewed"].id,
        via=via,
        description="early review",
    )
    assert response.status_code == 400, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])


@pytest.mark.parametrize("via", ["body", "status"])
def test_reviewed_write_does_not_land_on_a_different_sample(client, db_session, via):
    """The incomplete sample in the URL is not reviewed, and neither is the sibling.

    The sibling's tests are already complete. A fix that authorizes that other
    sample and then writes Reviewed must still fail this test.
    """
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    response = _patch(
        client,
        world["reviewer_headers"],
        world["sample"].id,
        world["reviewed"].id,
        via=via,
    )
    assert response.status_code == 400, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])


@pytest.mark.parametrize("via", ["body", "status"])
def test_reviewer_can_set_reviewed_when_every_active_test_is_complete(client, db_session, via):
    world = _world(
        db_session,
        tests_complete=True,
        extra_incomplete=False,
        inactive_incomplete=True,
    )
    response = _patch(
        client,
        world["reviewer_headers"],
        world["sample"].id,
        world["reviewed"].id,
        via=via,
    )
    assert response.status_code == 200, response.text
    status_id, _description, modified_by = _status_of(db_session, world["sample"].id)
    assert status_id == world["reviewed"].id
    assert modified_by == world["reviewer"].id
    sibling_status, _, _ = _status_of(db_session, world["sibling"].id)
    assert sibling_status == world["sibling"].status

    visible = client.get(
        f"/samples/{world['sample'].id}",
        headers=world["reader_headers"],
    )
    assert visible.status_code == 200, visible.text
    assert visible.json()["status"] == str(world["reviewed"].id)


@pytest.mark.parametrize("via", ["body", "status"])
def test_reviewer_can_set_reported_while_a_test_is_incomplete(client, db_session, via):
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    response = _patch(
        client,
        world["reviewer_headers"],
        world["sample"].id,
        world["reported"].id,
        via=via,
    )
    assert response.status_code == 200, response.text
    status_id, _, _ = _status_of(db_session, world["sample"].id)
    assert status_id == world["reported"].id
    sibling_status, _, _ = _status_of(db_session, world["sibling"].id)
    assert sibling_status == world["sibling"].status


@pytest.mark.parametrize("via", ["body", "status"])
def test_technician_can_set_a_non_approval_sample_status(client, db_session, via):
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    response = _patch(
        client,
        world["technician_headers"],
        world["sample"].id,
        world["testing_complete"].id,
        via=via,
        description="bench note",
    )
    assert response.status_code == 200, response.text
    status_id, description, _modified_by = _status_of(db_session, world["sample"].id)
    assert status_id == world["testing_complete"].id
    if via == "body":
        assert description == "bench note"
    sibling_status, _, _ = _status_of(db_session, world["sibling"].id)
    assert sibling_status == world["sibling"].status


def test_technician_can_still_edit_the_description(client, db_session):
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    response = client.patch(
        f"/samples/{world['sample'].id}",
        json={"description": "bench note"},
        headers=world["technician_headers"],
    )
    assert response.status_code == 200, response.text
    status_id, description, _modified_by = _status_of(db_session, world["sample"].id)
    assert status_id == world["sample"].status
    assert description == "bench note"


@pytest.mark.parametrize("via", ["body", "status"])
def test_status_from_another_list_is_rejected(client, db_session, via):
    world = _world(db_session, tests_complete=True, extra_incomplete=False)
    response = _patch(
        client,
        world["reviewer_headers"],
        world["sample"].id,
        world["other_list_entry"].id,
        via=via,
        description="wrong list",
    )
    assert response.status_code == 400, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])


@pytest.mark.parametrize("via", ["body", "status"])
def test_inactive_sample_status_entry_is_rejected(client, db_session, via):
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    response = _patch(
        client,
        world["technician_headers"],
        world["sample"].id,
        world["inactive_status"].id,
        via=via,
        description="inactive status",
    )
    assert response.status_code == 400, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])


@pytest.mark.parametrize("via", ["body", "status"])
def test_sample_status_list_alias_is_accepted_for_a_non_approval_status(client, db_session, via):
    world = _world(db_session, tests_complete=False, extra_incomplete=True)
    assert world["legacy_received"].list.name in SAMPLE_STATUS_LISTS
    response = _patch(
        client,
        world["technician_headers"],
        world["sample"].id,
        world["legacy_received"].id,
        via=via,
    )
    assert response.status_code == 200, response.text
    status_id, _, _ = _status_of(db_session, world["sample"].id)
    assert status_id == world["legacy_received"].id


def test_technician_cannot_use_the_review_route(client, db_session):
    world = _world(db_session, tests_complete=True, extra_incomplete=False)
    test_row = (
        db_session.query(TestRecord)
        .filter(TestRecord.sample_id == world["sample"].id, TestRecord.active == True)  # noqa: E712
        .one()
    )
    response = client.patch(
        f"/tests/{test_row.id}/review",
        json={"review_date": "2026-05-20T12:00:00Z"},
        headers=world["technician_headers"],
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, world["sample"], world["sibling"])
    db_session.expire_all()
    stored = db_session.get(TestRecord, test_row.id)
    assert stored.status == test_row.status
    assert stored.review_date is None


def _plant_incomplete_test_after_first_tests_read(session, sample_id, analysis_id, status_id, actor_id):
    """Insert an incomplete test after the handler has already read tests once.

    A single completeness read, including one that reloads the sample and then
    writes, still stores Reviewed. The insert is visible to a later tests read
    and to a status update that itself requires no incomplete test. The insert
    runs on this connection, so a lock taken by an earlier read does not hide it.
    """
    state = {"busy": False, "planted": False, "saw_tests": False}
    connection = session.connection()

    def _before(conn, cursor, statement, parameters, context, executemany):  # noqa: ARG001
        if state["busy"] or state["planted"]:
            return
        sql = " ".join(str(statement).lower().split())
        if sql.startswith("insert"):
            return
        is_tests_read = sql.startswith("select") and (
            " from tests" in sql or " join tests" in sql
        )
        is_status_write = (
            (sql.startswith("update samples") or sql.startswith("update public.samples"))
            and "status" in sql
        )
        # One statement that both reads tests and writes status has to see the
        # new row. A plain tests read is allowed to run once against the rows
        # that were already complete.
        if is_status_write and is_tests_read:
            _plant(conn)
            return
        if is_tests_read and not state["saw_tests"]:
            state["saw_tests"] = True
            return
        if state["saw_tests"] and (is_tests_read or is_status_write):
            _plant(conn)
            return
        if is_status_write:
            _plant(conn)

    def _plant(conn):
        state["busy"] = True
        state["planted"] = True
        try:
            conn.execute(
                text(
                    """
                    INSERT INTO tests (
                        id, name, sample_id, analysis_id, status, active,
                        created_at, modified_at, created_by, modified_by
                    ) VALUES (
                        :id, :name, :sample_id, :analysis_id, :status, true,
                        :now, :now, :actor_id, :actor_id
                    )
                    """
                ),
                {
                    "id": uuid4(),
                    "name": f"LATE-{uuid4().hex[:8]}",
                    "sample_id": sample_id,
                    "analysis_id": analysis_id,
                    "status": status_id,
                    "now": datetime.now(timezone.utc),
                    "actor_id": actor_id,
                },
            )
        finally:
            state["busy"] = False

    event.listen(connection, "before_cursor_execute", _before)
    return state, connection, _before


@pytest.mark.parametrize("via", ["body", "status"])
def test_reviewed_is_blocked_when_an_incomplete_test_appears_after_the_first_read(
    client, db_session, via
):
    world = _world(db_session, tests_complete=True, extra_incomplete=False)
    state, connection, hook = _plant_incomplete_test_after_first_tests_read(
        db_session,
        world["sample"].id,
        world["analysis"].id,
        world["in_process"].id,
        world["reviewer"].id,
    )
    try:
        response = _patch(
            client,
            world["reviewer_headers"],
            world["sample"].id,
            world["reviewed"].id,
            via=via,
            description="stale completeness check",
        )
    finally:
        event.remove(connection, "before_cursor_execute", hook)

    assert state["planted"]
    assert response.status_code == 400, response.text
    status_id, description, modified_by = _status_of(db_session, world["sample"].id)
    assert status_id == world["sample"].status, (
        f"Reviewed was stored (planted={state['planted']}, saw_tests={state['saw_tests']})"
    )
    assert description == world["sample"].description
    assert modified_by == world["sample"].modified_by
    sibling_status, _, _ = _status_of(db_session, world["sibling"].id)
    assert sibling_status == world["sibling"].status
