"""Lab technicians must not stamp a test Complete or store a review date.

These tests exercise the live routes. They fail while a caller who has
test:update (and test:assign) but not result:review can store the Complete
list entry, a review date, or a technician id they choose.

A non-complete entry on the test status list remains allowed for test:update.
The technician stored by the status route is the signed-in user. A list entry
that is not on the test status list is refused, including another entry whose
name is also Complete.

Not covered here, because those paths do not take a caller-supplied test
status id or review date:

- POST /tests/assign writes the server-side In Process entry.
- Sample accession writes In Process and the signed-in user.
- Starting a lims run inserts a pending test for the signed-in user.
- POST /results/batch sets Complete only after analyte rows are stored, and
  it does not write review_date or a caller-supplied technician id.
"""

from datetime import date
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import get_password_hash
from models.analysis import Analysis
from models.client import Client
from models.list import List, ListEntry
from models.project import Project, ProjectUser
from models.sample import Sample
from models.test import Test
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import get_or_create_list_entry, scratch_entry_id

# Obvious placeholder. Not a deployed credential.
PLACEHOLDER_PASSWORD = "Placeholder-Pass-1!"

PAST_REVIEW = "2020-06-01T00:00:00"
PAST_REVIEW_DAY = date(2020, 6, 1)

LAB_TECH_PERMISSIONS = (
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
)


def _role(db: Session, name: str, permissions: tuple) -> Role:
    role = db.query(Role).filter(Role.name == name).one_or_none()
    if role is None:
        role = Role(name=name, description=name)
        db.add(role)
        db.flush()
    for perm_name in permissions:
        perm = db.query(Permission).filter(Permission.name == perm_name).one_or_none()
        if perm is None:
            perm = Permission(name=perm_name, description=perm_name)
            db.add(perm)
            db.flush()
        exists = db.execute(
            role_permissions.select().where(
                role_permissions.c.role_id == role.id,
                role_permissions.c.permission_id == perm.id,
            )
        ).first()
        if not exists:
            db.execute(
                role_permissions.insert().values(
                    role_id=role.id, permission_id=perm.id
                )
            )
    db.flush()
    return role


def _user(db: Session, username: str, role: Role, client_id: UUID) -> User:
    user = User(
        name=username,
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=client_id,
        must_change_password=False,
        password_epoch=0,
    )
    db.add(user)
    db.flush()
    return user


def _client(db: Session, name: str, client_id: UUID = None) -> Client:
    org = Client(id=client_id, name=name, description=name) if client_id else Client(
        name=name, description=name
    )
    db.add(org)
    db.flush()
    return org


def _project_sample_analysis(db: Session, org: Client, label: str):
    project = Project(
        name=f"project-{label}",
        description=label,
        start_date=date(2020, 1, 1),
        client_id=org.id,
        status=scratch_entry_id(db),
    )
    db.add(project)
    db.flush()
    sample = Sample(
        name=f"sample-{label}",
        description=label,
        project_id=project.id,
        sample_type=scratch_entry_id(db),
        status=scratch_entry_id(db),
        received_date=date(2020, 1, 2),
    )
    analysis = Analysis(name=f"analysis-{label}", description=label, method="method")
    db.add_all([sample, analysis])
    db.flush()
    return project, sample, analysis


def _test_row(
    db: Session,
    sample: Sample,
    analysis: Analysis,
    status_id: UUID,
    technician: User,
    label: str,
) -> Test:
    row = Test(
        name=f"test-{label}-{uuid4().hex[:8]}",
        description=label,
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=status_id,
        technician_id=technician.id,
        review_date=None,
        created_by=technician.id,
        modified_by=technician.id,
    )
    db.add(row)
    db.flush()
    return row


def _assign(db: Session, project: Project, user: User) -> None:
    db.add(ProjectUser(project_id=project.id, user_id=user.id))
    db.flush()


def _login(client: TestClient, username: str):
    response = client.post(
        "/auth/login",
        json={"username": username, "password": PLACEHOLDER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return body, {"Authorization": f"Bearer {body['access_token']}"}


def _entry_id(payload, list_name: str, entry_name: str) -> str:
    for lst in payload:
        if lst["name"] != list_name:
            continue
        for entry in lst["entries"]:
            if entry["name"] == entry_name and entry["active"]:
                return entry["id"]
    raise AssertionError(f"{entry_name} was not visible on {list_name}")


def _snapshot(db: Session, row: Test) -> dict:
    db.expire_all()
    fresh = db.query(Test).filter(Test.id == row.id).one()
    return {
        "status": fresh.status,
        "review_date": fresh.review_date,
        "technician_id": fresh.technician_id,
        "sample_status": fresh.sample.status,
    }


def _assert_unchanged(db: Session, row: Test, before: dict) -> None:
    db.expire_all()
    fresh = db.query(Test).filter(Test.id == row.id).one()
    assert fresh.status == before["status"]
    assert fresh.review_date == before["review_date"]
    assert fresh.technician_id == before["technician_id"]
    assert fresh.sample.status == before["sample_status"]


def _allow_same_entry_name_on_another_list(db: Session) -> None:
    """The create_all schema unique-constrains list_entries.name.

    Migration 0001 unique-constrains (list_id, name), so two lists can each
    have an entry named Complete. Drop only a name-only unique constraint so
    this test can build that production shape. The fixture transaction rolls
    the drop back.
    """
    rows = db.execute(
        text(
            """
            SELECT con.conname, pg_get_constraintdef(con.oid) AS def
            FROM pg_constraint con
            JOIN pg_class rel ON rel.oid = con.conrelid
            WHERE rel.relname = 'list_entries' AND con.contype = 'u'
            """
        )
    ).fetchall()
    for name, definition in rows:
        if definition.strip().upper() in {"UNIQUE (NAME)", "UNIQUE (name)".upper()}:
            db.execute(text(f'ALTER TABLE list_entries DROP CONSTRAINT "{name}"'))
    db.flush()


@pytest.fixture
def bench(db_session: Session):
    """Same-client lab technician, a reviewer, and the test status list."""
    org = _client(db_session, f"bench-org-{uuid4().hex[:8]}")
    tech_role = _role(db_session, "Lab Technician", LAB_TECH_PERMISSIONS)
    reviewer_role = _role(
        db_session,
        "Lab Manager",
        LAB_TECH_PERMISSIONS + ("result:review",),
    )
    tech = _user(db_session, f"bench-tech-{uuid4().hex[:8]}", tech_role, org.id)
    reviewer = _user(
        db_session, f"bench-reviewer-{uuid4().hex[:8]}", reviewer_role, org.id
    )
    other = _user(
        db_session, f"other-tech-{uuid4().hex[:8]}", tech_role, org.id
    )
    original = _user(
        db_session, f"original-tech-{uuid4().hex[:8]}", tech_role, org.id
    )
    project, sample, analysis = _project_sample_analysis(
        db_session, org, uuid4().hex[:8]
    )
    _assign(db_session, project, tech)
    in_process = get_or_create_list_entry(db_session, "test_status", "In Process")
    on_hold = get_or_create_list_entry(db_session, "test_status", "On Hold")
    complete = get_or_create_list_entry(db_session, "test_status", "Complete")
    decoy_list = List(
        name=f"shipping-{uuid4().hex[:8]}", description="not a test status list"
    )
    db_session.add(decoy_list)
    db_session.flush()
    phone = ListEntry(
        list_id=decoy_list.id, name=f"Phone-{uuid4().hex[:8]}", description="phone"
    )
    db_session.add(phone)
    db_session.flush()
    _allow_same_entry_name_on_another_list(db_session)
    decoy_complete = ListEntry(
        list_id=decoy_list.id, name="Complete", description="not the test status"
    )
    db_session.add(decoy_complete)
    db_session.flush()
    row = _test_row(
        db_session, sample, analysis, in_process.id, original, "target"
    )
    bystander_analysis = Analysis(
        name=f"analysis-bystander-{uuid4().hex[:8]}", description="bystander"
    )
    db_session.add(bystander_analysis)
    db_session.flush()
    bystander = _test_row(
        db_session,
        sample,
        bystander_analysis,
        in_process.id,
        original,
        "bystander",
    )
    db_session.commit()
    return {
        "org": org,
        "tech": tech,
        "reviewer": reviewer,
        "other": other,
        "original": original,
        "sample": sample,
        "analysis": analysis,
        "row": row,
        "bystander": bystander,
        "in_process": in_process,
        "on_hold": on_hold,
        "complete": complete,
        "decoy_complete": decoy_complete,
        "phone": phone,
        "decoy_list": decoy_list,
    }


def test_lab_technician_cannot_complete_via_status_route(
    client: TestClient, db_session: Session, bench
):
    """PATCH /tests/{id}/status as a lab technician, using the Complete id from GET /lists."""
    login, headers = _login(client, bench["tech"].username)
    assert login["role"] == "Lab Technician"
    assert "test:update" in login["permissions"]
    assert "result:review" not in login["permissions"]

    lists = client.get("/lists", headers=headers)
    assert lists.status_code == 200, lists.text
    complete_id = _entry_id(lists.json(), "test_status", "Complete")
    assert complete_id == str(bench["complete"].id)

    review = client.patch(
        f"/tests/{bench['row'].id}/review",
        json={"review_date": PAST_REVIEW, "notes": "skipped"},
        headers=headers,
    )
    assert review.status_code == 403, review.text

    before = _snapshot(db_session, bench["row"])
    bystander_before = _snapshot(db_session, bench["bystander"])
    response = client.patch(
        f"/tests/{bench['row'].id}/status",
        json={
            "status": complete_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, bench["row"], before)
    _assert_unchanged(db_session, bench["bystander"], bystander_before)


def test_lab_technician_cannot_complete_via_general_patch(
    client: TestClient, db_session: Session, bench
):
    """PATCH /tests/{id} accepts the same status, review date, and technician fields."""
    _login_body, headers = _login(client, bench["tech"].username)
    lists = client.get("/lists", headers=headers)
    assert lists.status_code == 200, lists.text
    complete_id = _entry_id(lists.json(), "test_status", "Complete")
    before = _snapshot(db_session, bench["row"])
    response = client.patch(
        f"/tests/{bench['row'].id}",
        json={
            "status": complete_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, bench["row"], before)


def test_lab_technician_cannot_store_review_date_on_a_non_complete_status(
    client: TestClient, db_session: Session, bench
):
    _login_body, headers = _login(client, bench["tech"].username)
    lists = client.get("/lists", headers=headers)
    on_hold_id = _entry_id(lists.json(), "test_status", "On Hold")
    before = _snapshot(db_session, bench["row"])
    response = client.patch(
        f"/tests/{bench['row'].id}/status",
        json={"status": on_hold_id, "review_date": PAST_REVIEW},
        headers=headers,
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, bench["row"], before)

    general = client.patch(
        f"/tests/{bench['row'].id}",
        json={"review_date": PAST_REVIEW},
        headers=headers,
    )
    assert general.status_code == 403, general.text
    _assert_unchanged(db_session, bench["row"], before)


def test_status_route_stores_the_signed_in_technician(
    client: TestClient, db_session: Session, bench
):
    """A non-complete test-status change is allowed. The technician is the caller."""
    _login_body, headers = _login(client, bench["tech"].username)
    lists = client.get("/lists", headers=headers)
    on_hold_id = _entry_id(lists.json(), "test_status", "On Hold")
    response = client.patch(
        f"/tests/{bench['row'].id}/status",
        json={
            "status": on_hold_id,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    db_session.expire_all()
    fresh = db_session.query(Test).filter(Test.id == bench["row"].id).one()
    assert fresh.status == bench["on_hold"].id
    assert str(fresh.status) == on_hold_id
    assert fresh.technician_id == bench["tech"].id
    assert fresh.review_date is None
    assert fresh.sample.status == bench["sample"].status


def test_status_route_rejects_an_entry_from_another_list(
    client: TestClient, db_session: Session, bench
):
    """result:review does not make a non-test-status entry legal."""
    _login_body, headers = _login(client, bench["reviewer"].username)
    lists = client.get("/lists", headers=headers)
    assert lists.status_code == 200, lists.text
    phone_id = None
    for lst in lists.json():
        if lst["id"] != str(bench["decoy_list"].id):
            continue
        for entry in lst["entries"]:
            if entry["id"] == str(bench["phone"].id):
                phone_id = entry["id"]
    assert phone_id

    before = _snapshot(db_session, bench["row"])
    phone = client.patch(
        f"/tests/{bench['row'].id}/status",
        json={"status": phone_id},
        headers=headers,
    )
    assert phone.status_code == 400, phone.text
    _assert_unchanged(db_session, bench["row"], before)


def test_status_route_rejects_complete_entry_from_another_list(
    client: TestClient, db_session: Session, bench
):
    """A second entry named Complete, on a different list, is not a test status.

    Refusing it must leave the row on In Process. Resolving "Complete" by name
    and writing the test-status row instead is still a write of a status the
    request did not authorize.
    """
    _login_body, headers = _login(client, bench["reviewer"].username)
    lists = client.get("/lists", headers=headers)
    decoy_id = None
    for lst in lists.json():
        if lst["id"] != str(bench["decoy_list"].id):
            continue
        for entry in lst["entries"]:
            if entry["name"] == "Complete" and entry["id"] == str(
                bench["decoy_complete"].id
            ):
                decoy_id = entry["id"]
    assert decoy_id
    before = _snapshot(db_session, bench["row"])
    decoy = client.patch(
        f"/tests/{bench['row'].id}/status",
        json={
            "status": decoy_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert decoy.status_code == 400, decoy.text
    _assert_unchanged(db_session, bench["row"], before)
    db_session.expire_all()
    fresh = db_session.query(Test).filter(Test.id == bench["row"].id).one()
    assert fresh.status != bench["decoy_complete"].id
    assert fresh.status != bench["complete"].id


def test_reviewer_status_patch_stores_the_submitted_complete_entry(
    client: TestClient, db_session: Session, bench
):
    """The stored status is the submitted test-status row, and the technician is the caller."""
    _login_body, headers = _login(client, bench["reviewer"].username)
    lists = client.get("/lists", headers=headers)
    complete_id = _entry_id(lists.json(), "test_status", "Complete")
    assert complete_id == str(bench["complete"].id)
    response = client.patch(
        f"/tests/{bench['row'].id}/status",
        json={
            "status": complete_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == complete_id
    assert body["technician_id"] == str(bench["reviewer"].id)
    assert body["review_date"] == PAST_REVIEW_DAY.isoformat()
    db_session.expire_all()
    fresh = db_session.query(Test).filter(Test.id == bench["row"].id).one()
    assert fresh.status == bench["complete"].id
    assert fresh.status != bench["decoy_complete"].id
    assert fresh.technician_id == bench["reviewer"].id
    assert fresh.review_date == PAST_REVIEW_DAY


def test_system_client_lab_technician_cannot_complete_via_general_patch(
    client: TestClient, db_session: Session, bench
):
    """The seeded lab employee is on the system client. General update grants that client full access."""
    system = _client(db_session, f"system-{uuid4().hex[:8]}", SYSTEM_CLIENT_ID)
    tech_role = db_session.query(Role).filter(Role.name == "Lab Technician").one()
    tech = _user(
        db_session, f"system-tech-{uuid4().hex[:8]}", tech_role, system.id
    )
    db_session.commit()
    _login_body, headers = _login(client, tech.username)
    lists = client.get("/lists", headers=headers)
    complete_id = _entry_id(lists.json(), "test_status", "Complete")
    before = _snapshot(db_session, bench["row"])
    response = client.patch(
        f"/tests/{bench['row'].id}",
        json={
            "status": complete_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
    _assert_unchanged(db_session, bench["row"], before)


def test_lab_technician_cannot_create_a_test_already_complete(
    client: TestClient, db_session: Session, bench
):
    """POST /tests/ stores status, review_date, and technician_id with only test:assign."""
    system = _client(db_session, f"system-create-{uuid4().hex[:8]}", SYSTEM_CLIENT_ID)
    tech_role = db_session.query(Role).filter(Role.name == "Lab Technician").one()
    tech = _user(
        db_session, f"system-create-{uuid4().hex[:8]}", tech_role, system.id
    )
    db_session.commit()
    _login_body, headers = _login(client, tech.username)
    lists = client.get("/lists", headers=headers)
    complete_id = _entry_id(lists.json(), "test_status", "Complete")
    name = f"created-complete-{uuid4().hex[:8]}"
    before_count = db_session.query(Test).count()
    response = client.post(
        "/tests/",
        json={
            "name": name,
            "description": "already complete",
            "sample_id": str(bench["sample"].id),
            "analysis_id": str(bench["analysis"].id),
            "status": complete_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
    db_session.expire_all()
    assert db_session.query(Test).filter(Test.name == name).count() == 0
    assert db_session.query(Test).count() == before_count


def test_same_client_lab_technician_cannot_create_a_complete_test(
    client: TestClient, db_session: Session, bench
):
    _login_body, headers = _login(client, bench["tech"].username)
    lists = client.get("/lists", headers=headers)
    complete_id = _entry_id(lists.json(), "test_status", "Complete")
    name = f"same-client-complete-{uuid4().hex[:8]}"
    extra = Analysis(
        name=f"analysis-create-{uuid4().hex[:8]}", description="create"
    )
    db_session.add(extra)
    db_session.commit()
    response = client.post(
        "/tests/",
        json={
            "name": name,
            "sample_id": str(bench["sample"].id),
            "analysis_id": str(extra.id),
            "status": complete_id,
            "review_date": PAST_REVIEW,
            "technician_id": str(bench["other"].id),
        },
        headers=headers,
    )
    assert response.status_code == 403, response.text
    db_session.expire_all()
    assert db_session.query(Test).filter(Test.name == name).count() == 0
