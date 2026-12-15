"""PATCH /tests/{test_id} cannot move a test onto another sample.

Results point at the test, not the sample, so moving a reviewed test would
report its results, with the original review date, against another specimen.
"""
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import create_access_token, get_password_hash
from models.analysis import Analysis, Analyte
from models.client import Client
from models.project import Project
from models.result import Result
from models.sample import Sample
from models.test import Test as TestRecord
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import scratch_entry_id

REVIEW_DAY = date(2024, 3, 15)
REPORTED = "approved-on-specimen-a"
TECH_PERMISSIONS = ("sample:read", "test:update", "result:read")


def _get_or_create(session, model, name):
    obj = session.query(model).filter(model.name == name).one_or_none()
    if obj is None:
        obj = model(name=name, description=name)
        session.add(obj)
        session.flush()
    return obj


def _technician(session, suffix):
    role = _get_or_create(session, Role, "Lab Technician")
    for name in TECH_PERMISSIONS:
        perm = _get_or_create(session, Permission, name)
        exists = session.execute(
            role_permissions.select().where(
                role_permissions.c.role_id == role.id,
                role_permissions.c.permission_id == perm.id,
            )
        ).first()
        if not exists:
            session.execute(
                role_permissions.insert().values(role_id=role.id, permission_id=perm.id)
            )
    if session.get(Client, SYSTEM_CLIENT_ID) is None:
        session.add(
            Client(id=SYSTEM_CLIENT_ID, name="System", description="System", billing_info={})
        )
        session.flush()
    user = User(
        name=f"tech-{suffix}",
        username=f"tech-{suffix}",
        email=f"tech-{suffix}@example.test",
        password_hash=get_password_hash("placeholder-not-a-secret"),
        role_id=role.id,
        client_id=SYSTEM_CLIENT_ID,
        must_change_password=False,
        password_epoch=0,
    )
    session.add(user)
    session.flush()
    token = create_access_token(
        {"sub": str(user.id), "username": user.username, "role": role.name, "permissions": []}
    )
    return user, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def reviewed(db_session):
    suffix = uuid4().hex[:8]
    actor, headers = _technician(db_session, suffix)
    sponsor = Client(name=f"Sponsor {suffix}", description="sponsor", billing_info={})
    db_session.add(sponsor)
    db_session.flush()
    kind = scratch_entry_id(db_session)
    project = Project(
        name=f"Project {suffix}",
        description="project",
        start_date=date(2024, 1, 1),
        client_id=sponsor.id,
        status=kind,
        created_by=actor.id,
        modified_by=actor.id,
    )
    db_session.add(project)
    db_session.flush()
    samples = []
    for label in ("A", "B"):
        sample = Sample(
            name=f"SAMPLE-{label}-{suffix}",
            description=label,
            project_id=project.id,
            sample_type=kind,
            status=kind,
            matrix=kind,
            created_by=actor.id,
            modified_by=actor.id,
        )
        db_session.add(sample)
        samples.append(sample)
    analysis = Analysis(name=f"Analysis {suffix}", created_by=actor.id, modified_by=actor.id)
    analyte = Analyte(name=f"Analyte {suffix}", created_by=actor.id, modified_by=actor.id)
    db_session.add_all([analysis, analyte])
    db_session.flush()
    lab_test = TestRecord(
        name=f"Reviewed test {suffix}",
        sample_id=samples[0].id,
        analysis_id=analysis.id,
        status=kind,
        review_date=REVIEW_DAY,
        created_by=actor.id,
        modified_by=actor.id,
    )
    db_session.add(lab_test)
    db_session.flush()
    result = Result(
        test_id=lab_test.id,
        analyte_id=analyte.id,
        raw_result=REPORTED,
        reported_result=REPORTED,
        entry_date=REVIEW_DAY,
        entered_by=actor.id,
        created_by=actor.id,
        modified_by=actor.id,
        replicate=1,
    )
    db_session.add(result)
    db_session.flush()
    return {
        "headers": headers,
        "sample_a": samples[0],
        "sample_b": samples[1],
        "lab_test": lab_test,
        "result": result,
    }


def _assert_on_sample_a(db_session, world):
    db_session.expire_all()
    row = db_session.execute(
        text("SELECT sample_id, review_date, description FROM tests WHERE id = :id"),
        {"id": world["lab_test"].id},
    ).one()
    assert row.sample_id == world["sample_a"].id
    assert row.review_date == REVIEW_DAY
    result = db_session.execute(
        text("SELECT test_id FROM results WHERE id = :id"),
        {"id": world["result"].id},
    ).one()
    assert result.test_id == world["lab_test"].id
    return row


@pytest.mark.parametrize(
    "body",
    [
        lambda w: {"sample_id": str(w["sample_b"].id)},
        lambda w: {"sample_id": str(w["sample_b"].id).upper()},
        lambda w: {"sample_id": w["sample_b"].id.hex},
        lambda w: {"description": "moved", "sample_id": str(w["sample_b"].id)},
        lambda w: {"sample_id": None},
    ],
    ids=["plain", "uppercase", "hex", "with-other-fields", "null"],
)
def test_same_sponsor_technician_cannot_move_reviewed_test(client, db_session, reviewed, body):
    response = client.patch(
        f"/tests/{reviewed['lab_test'].id}",
        json=body(reviewed),
        headers=reviewed["headers"],
    )
    assert response.status_code in (400, 422), response.text
    row = _assert_on_sample_a(db_session, reviewed)
    assert row.description != "moved"

    listed_b = client.get(
        f"/tests?sample_id={reviewed['sample_b'].id}", headers=reviewed["headers"]
    )
    assert listed_b.status_code == 200, listed_b.text
    assert all(t["id"] != str(reviewed["lab_test"].id) for t in listed_b.json()["tests"])


def test_echoing_the_current_sample_still_saves(client, db_session, reviewed):
    response = client.patch(
        f"/tests/{reviewed['lab_test'].id}",
        json={"sample_id": str(reviewed["sample_a"].id), "description": "bench note"},
        headers=reviewed["headers"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["sample_id"] == str(reviewed["sample_a"].id)
    assert response.json()["review_date"] == REVIEW_DAY.isoformat()
    row = _assert_on_sample_a(db_session, reviewed)
    assert row.description == "bench note"
