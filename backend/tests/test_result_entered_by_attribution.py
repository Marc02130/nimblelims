"""Result attribution must be the authenticated user.

POST /results/ stores ResultCreate.entered_by from the body. PATCH
/results/{id} copies a client entered_by for any caller with result:update.
These tests fail while that is true and pass once create ignores the client
value and update changes entered_by only for a caller who also has
result:review.

Not covered, because those paths set entered_by from the authenticated user
and do not accept it from the client:

- POST /results/batch (backend/app/routers/results.py, enter_batch_results_us28)
- result promotion (backend/app/services/result_promotion_service.py)
- result acceptance (backend/app/services/result_acceptance_service.py)
"""
from datetime import date
from uuid import uuid4

import pytest
from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import get_password_hash
from models.analysis import Analyte, Analysis
from models.client import Client
from models.flexible_experiment import LimsRun
from models.project import Project, ProjectUser
from models.result import Result
from models.sample import Sample
from models.test import Test as LabTest
from models.user import Permission, Role, User
from tests._fk_helpers import scratch_entry_id
from tests.conftest import _get_or_create, _grant

# Obvious placeholder for a user created in this test. Not a deployed secret.
PLACEHOLDER_PASSWORD = "placeholder-password"


def _role(db_session, name, permission_names):
    role = _get_or_create(db_session, Role, name, name)
    perms = [
        _get_or_create(db_session, Permission, perm, perm) for perm in permission_names
    ]
    _grant(db_session, role, perms)
    return role


def _person(db_session, client_id, role, username):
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


def _login(client, username):
    response = client.post(
        "/auth/login",
        json={"username": username, "password": PLACEHOLDER_PASSWORD},
    )
    assert response.status_code == 200
    body = response.json()
    return body["permissions"], {"Authorization": f"Bearer {body['access_token']}"}


@pytest.fixture
def attribution_world(db_session):
    """System-client lab tech, the seeded role that can enter results.

    The other person is the sample's created_by. An editor has result:update
    and not result:review. A reviewer has both, matching Lab Manager.
    """
    system = db_session.query(Client).filter(Client.id == SYSTEM_CLIENT_ID).one_or_none()
    if system is None:
        system = Client(
            id=SYSTEM_CLIENT_ID,
            name="System",
            description="System client",
            billing_info={},
            active=True,
        )
        db_session.add(system)
        db_session.flush()

    tech_role = _role(
        db_session,
        "Lab Technician",
        ["sample:read", "result:enter", "result:read"],
    )
    editor_role = _role(
        db_session,
        f"Result Editor {uuid4().hex[:8]}",
        ["result:update", "result:read"],
    )
    reviewer_role = _role(
        db_session,
        "Lab Manager",
        ["result:update", "result:review", "result:read"],
    )
    bystander_role = _role(db_session, f"Bystander {uuid4().hex[:8]}", ["sample:read"])

    suffix = uuid4().hex[:8]
    technician = _person(db_session, system.id, tech_role, f"tech-{suffix}")
    editor = _person(db_session, system.id, editor_role, f"editor-{suffix}")
    reviewer = _person(db_session, system.id, reviewer_role, f"reviewer-{suffix}")
    author = _person(db_session, system.id, bystander_role, f"author-{suffix}")

    status_id = scratch_entry_id(db_session)
    project = Project(
        name=f"Attribution Project {suffix}",
        description="Project the technician can enter results for",
        start_date=date(2024, 1, 1),
        client_id=system.id,
        status=status_id,
        created_by=author.id,
        modified_by=author.id,
    )
    db_session.add(project)
    db_session.flush()
    db_session.add(
        ProjectUser(project_id=project.id, user_id=technician.id, granted_by=author.id)
    )
    db_session.add(
        ProjectUser(project_id=project.id, user_id=editor.id, granted_by=author.id)
    )
    db_session.add(
        ProjectUser(project_id=project.id, user_id=reviewer.id, granted_by=author.id)
    )

    sample = Sample(
        name=f"Attribution Sample {suffix}",
        description="Created by someone other than the technician",
        sample_type=status_id,
        status=status_id,
        matrix=status_id,
        project_id=project.id,
        created_by=author.id,
        modified_by=author.id,
    )
    analysis = Analysis(
        name=f"Attribution Analysis {suffix}",
        created_by=author.id,
        modified_by=author.id,
    )
    analyte = Analyte(
        name=f"Attribution Analyte {suffix}",
        created_by=author.id,
        modified_by=author.id,
    )
    other_analyte = Analyte(
        name=f"Other Analyte {suffix}",
        created_by=author.id,
        modified_by=author.id,
    )
    db_session.add_all([sample, analysis, analyte, other_analyte])
    db_session.flush()
    # Results are entered on a LIMS run. The run is only so create and update
    # reach the entered_by rules.
    run = LimsRun(
        name=f"Attribution run {suffix}",
        created_by=author.id,
        modified_by=author.id,
    )
    db_session.add(run)
    db_session.flush()
    lab_test = LabTest(
        name=f"Attribution Test {suffix}",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=status_id,
        lims_run_id=run.id,
        created_by=author.id,
        modified_by=author.id,
    )
    db_session.add(lab_test)
    db_session.flush()

    original = Result(
        test_id=lab_test.id,
        analyte_id=analyte.id,
        raw_result="original",
        reported_result="original",
        entry_date=date(2024, 6, 1),
        entered_by=technician.id,
        created_by=technician.id,
        modified_by=technician.id,
        replicate=1,
    )
    untouched = Result(
        test_id=lab_test.id,
        analyte_id=other_analyte.id,
        raw_result="untouched",
        reported_result="untouched",
        entry_date=date(2024, 6, 1),
        entered_by=technician.id,
        created_by=technician.id,
        modified_by=technician.id,
        replicate=1,
    )
    db_session.add_all([original, untouched])
    db_session.commit()
    return {
        "technician": technician,
        "editor": editor,
        "reviewer": reviewer,
        "author": author,
        "sample": sample,
        "lab_test": lab_test,
        "analyte": analyte,
        "original": original,
        "untouched": untouched,
    }


def _stored(db_session, result_id):
    db_session.expire_all()
    return db_session.query(Result).filter(Result.id == result_id).one()


def test_lab_tech_create_records_authenticated_user_not_sample_author(
    client, db_session, attribution_world
):
    """Attack path: sign in, read another user's id, POST it as entered_by."""
    world = attribution_world
    technician = world["technician"]
    permissions, headers = _login(client, technician.username)
    assert "result:enter" in permissions
    assert "result:review" not in permissions
    assert "result:update" not in permissions

    sample_response = client.get(f"/samples/{world['sample'].id}", headers=headers)
    assert sample_response.status_code == 200, sample_response.text
    claimed_author = sample_response.json()["created_by"]
    assert claimed_author == str(world["author"].id)
    assert claimed_author != str(technician.id)

    create_response = client.post(
        "/results/",
        headers=headers,
        json={
            "test_id": str(world["lab_test"].id),
            "analyte_id": str(world["analyte"].id),
            "raw_result": "42.0",
            "reported_result": "42",
            "entry_date": "2024-06-01",
            "entered_by": claimed_author,
            "replicate": 2,
        },
    )
    assert create_response.status_code == 200, create_response.text
    created = create_response.json()
    assert created["entered_by"] == str(technician.id)
    assert created["created_by"] == str(technician.id)

    stored = _stored(db_session, created["id"])
    assert stored.entered_by == technician.id
    assert stored.created_by == technician.id

    read_back = client.get(f"/results/{created['id']}", headers=headers)
    assert read_back.status_code == 200, read_back.text
    assert read_back.json()["entered_by"] == str(technician.id)
    assert read_back.json()["created_by"] == str(technician.id)


def test_lab_tech_create_with_own_id_records_caller(
    client, db_session, attribution_world
):
    technician = attribution_world["technician"]
    _, headers = _login(client, technician.username)
    response = client.post(
        "/results/",
        headers=headers,
        json={
            "test_id": str(attribution_world["lab_test"].id),
            "analyte_id": str(attribution_world["analyte"].id),
            "raw_result": "7",
            "reported_result": "7",
            "entry_date": "2024-06-01",
            "entered_by": str(technician.id),
            "replicate": 3,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entered_by"] == str(technician.id)
    assert body["created_by"] == str(technician.id)
    stored = _stored(db_session, body["id"])
    assert stored.entered_by == technician.id


def test_update_without_review_cannot_reassign_entered_by(
    client, db_session, attribution_world
):
    """result:update alone must not store a client-supplied author."""
    editor = attribution_world["editor"]
    technician = attribution_world["technician"]
    target = attribution_world["original"]
    other = attribution_world["untouched"]
    permissions, headers = _login(client, editor.username)
    assert "result:update" in permissions
    assert "result:review" not in permissions

    response = client.patch(
        f"/results/{target.id}",
        headers=headers,
        json={"entered_by": str(attribution_world["author"].id)},
    )
    stored = _stored(db_session, target.id)
    untouched = _stored(db_session, other.id)
    assert untouched.entered_by == technician.id
    assert stored.entered_by == technician.id
    assert stored.id == target.id
    if response.status_code == 200:
        body = response.json()
        assert body["id"] == str(target.id)
        assert body["entered_by"] == str(technician.id)
        assert stored.modified_by == editor.id
    else:
        assert response.status_code == 403
        assert stored.modified_by == technician.id
        assert stored.raw_result == "original"


def test_reviewer_update_may_reassign_entered_by_and_records_editor(
    client, db_session, attribution_world
):
    reviewer = attribution_world["reviewer"]
    target = attribution_world["original"]
    other = attribution_world["untouched"]
    permissions, headers = _login(client, reviewer.username)
    assert "result:review" in permissions
    assert "result:update" in permissions

    response = client.patch(
        f"/results/{target.id}",
        headers=headers,
        json={"entered_by": str(attribution_world["author"].id)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(target.id)
    assert body["entered_by"] == str(attribution_world["author"].id)
    assert body["modified_by"] == str(reviewer.id)

    stored = _stored(db_session, target.id)
    assert stored.entered_by == attribution_world["author"].id
    assert stored.modified_by == reviewer.id
    untouched = _stored(db_session, other.id)
    assert untouched.entered_by == attribution_world["technician"].id


def test_result_enter_without_update_cannot_reassign_entered_by(
    client, db_session, attribution_world
):
    technician = attribution_world["technician"]
    target = attribution_world["original"]
    _, headers = _login(client, technician.username)
    response = client.patch(
        f"/results/{target.id}",
        headers=headers,
        json={"entered_by": str(attribution_world["author"].id)},
    )
    assert response.status_code == 403
    stored = _stored(db_session, target.id)
    assert stored.entered_by == technician.id
    assert stored.modified_by == technician.id
    assert stored.raw_result == "original"
