"""Reviewed tests stay on the specimen that was reviewed.

PATCH /tests/{test_id} accepts sample_id and copies it onto the row after
test:update and a check of the test's current sample. Results point at the
test, not the sample, and the review date is left as it was. A caller who
can open both specimens can therefore make a reviewed test, and the results
on it, show up on the other specimen.

These tests run that request as lims_app with the shipped tests, samples,
results, and projects policies forced on. They fail while that move commits.

A caller may still edit other test fields, and may send the sample id the
test already has. Creating a test, assigning one, updating status, reviewing,
and deleting do not take a new sample id for an existing test, so they are
not exercised here.
"""
from datetime import date
from uuid import uuid4

from sqlalchemy import text

from app.core.rbac import SYSTEM_CLIENT_ID
from app.core.security import create_access_token, get_password_hash, get_user_permissions
from models.analysis import Analysis, Analyte
from models.client import Client
from models.project import Project, ProjectUser
from models.result import Result
from models.sample import Sample
from models.test import Test as TestRecord
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import scratch_entry_id

REVIEW_DAY = date(2024, 3, 15)
REPORTED = "approved-on-specimen-a"

TECH_PERMISSIONS = (
    "sample:read",
    "test:assign",
    "test:update",
    "result:enter",
    "result:read",
)
REVIEWER_PERMISSIONS = TECH_PERMISSIONS + ("result:review",)
READER_PERMISSIONS = ("sample:read", "result:read")

# Policies from 0029_enhance_rls_for_clients.py. FOR ALL with no WITH CHECK
# uses this expression for the new row as well. 0064 forces them on for
# lims_app, which is not a superuser and does not bypass row security.
_POLICIES = (
    (
        "projects",
        """
        CREATE POLICY projects_access ON projects
        FOR ALL
        USING (
            is_admin()
            OR has_project_access(id)
        )
        """,
    ),
    (
        "samples",
        """
        CREATE POLICY samples_access ON samples
        FOR ALL
        USING (
            is_admin()
            OR has_project_access(project_id)
        )
        """,
    ),
    (
        "tests",
        """
        CREATE POLICY tests_access ON tests
        FOR ALL
        USING (
            is_admin()
            OR EXISTS (
                SELECT 1 FROM samples s
                WHERE s.id = tests.sample_id
                AND has_project_access(s.project_id)
            )
        )
        """,
    ),
    (
        "results",
        """
        CREATE POLICY results_access ON results
        FOR ALL
        USING (
            is_admin()
            OR EXISTS (
                SELECT 1 FROM tests t
                JOIN samples s ON t.sample_id = s.id
                WHERE t.id = results.test_id
                AND has_project_access(s.project_id)
            )
        )
        """,
    ),
)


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


def _client(session, suffix, label):
    row = Client(
        name=f"{label} {suffix}",
        description=label,
        billing_info={},
    )
    session.add(row)
    session.flush()
    return row


def _project(session, suffix, label, client_id, actor):
    row = Project(
        name=f"{label} {suffix}",
        description=label,
        start_date=date(2024, 1, 1),
        client_id=client_id,
        status=scratch_entry_id(session),
        created_by=actor.id,
        modified_by=actor.id,
    )
    session.add(row)
    session.flush()
    return row


def _sample(session, suffix, label, project, actor, kind):
    row = Sample(
        name=f"{label}-{suffix}",
        description=label,
        project_id=project.id,
        sample_type=kind,
        status=kind,
        matrix=kind,
        created_by=actor.id,
        modified_by=actor.id,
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


def _world(
    session,
    *,
    actor_permissions,
    actor_role_name,
    cross_client,
    actor_on_system,
    assign_actor,
):
    suffix = uuid4().hex[:8]
    system = _system_client(session)
    source_client = _client(session, suffix, "Source sponsor")
    dest_client = source_client if not cross_client else _client(session, suffix, "Dest sponsor")
    actor_client_id = system.id if actor_on_system else source_client.id

    actor_role = _role(session, actor_role_name, actor_permissions)
    reader_role = _role(session, "Client", READER_PERMISSIONS)
    actor = _user(session, actor_client_id, actor_role, f"actor-{suffix}")
    source_reader = _user(session, source_client.id, reader_role, f"source-{suffix}")
    dest_reader = (
        source_reader
        if not cross_client
        else _user(session, dest_client.id, reader_role, f"dest-{suffix}")
    )

    source_project = _project(session, suffix, "Source project", source_client.id, actor)
    dest_project = (
        source_project
        if not cross_client
        else _project(session, suffix, "Dest project", dest_client.id, actor)
    )
    if assign_actor:
        _assign(session, source_project, actor, actor)
        if dest_project.id != source_project.id:
            _assign(session, dest_project, actor, actor)
    _assign(session, source_project, source_reader, actor)
    if dest_reader.id != source_reader.id:
        _assign(session, dest_project, dest_reader, actor)

    kind = scratch_entry_id(session)
    sample_a = _sample(session, suffix, "SAMPLE-A", source_project, actor, kind)
    sample_b = _sample(session, suffix, "SAMPLE-B", dest_project, actor, kind)
    analysis = Analysis(
        name=f"Analysis {suffix}",
        created_by=actor.id,
        modified_by=actor.id,
    )
    analyte = Analyte(
        name=f"Analyte {suffix}",
        created_by=actor.id,
        modified_by=actor.id,
    )
    session.add_all([analysis, analyte])
    session.flush()
    lab_test = TestRecord(
        name=f"Reviewed test {suffix}",
        description="reviewed on specimen A",
        sample_id=sample_a.id,
        analysis_id=analysis.id,
        status=kind,
        review_date=REVIEW_DAY,
        created_by=actor.id,
        modified_by=actor.id,
    )
    session.add(lab_test)
    session.flush()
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
    session.add(result)
    session.flush()
    return {
        "actor": actor,
        "actor_headers": _headers(actor, actor_role_name),
        "source_headers": _headers(source_reader, "Client"),
        "dest_headers": _headers(dest_reader, "Client"),
        "sample_a": sample_a,
        "sample_b": sample_b,
        "lab_test": lab_test,
        "result": result,
    }


def _enable_shipped_rls(session):
    """Apply the shipped policies and run the rest of the transaction as lims_app."""
    session.execute(text("GRANT USAGE ON SCHEMA public TO lims_app"))
    session.execute(
        text(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO lims_app"
        )
    )
    session.execute(
        text("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO lims_app")
    )
    session.execute(text("GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO lims_app"))
    for table, statement in _POLICIES:
        session.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        session.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
        session.execute(text(f"DROP POLICY IF EXISTS {table}_access ON {table}"))
        session.execute(text(statement))
    session.execute(text("SET LOCAL ROLE lims_app"))
    role = session.execute(
        text(
            "SELECT current_user, rolsuper, rolbypassrls "
            "FROM pg_roles WHERE rolname = current_user"
        )
    ).one()
    assert role[0] == "lims_app"
    assert role[1] is False
    assert role[2] is False
    forced = session.execute(
        text(
            "SELECT relrowsecurity AND relforcerowsecurity "
            "FROM pg_class WHERE relname = 'tests'"
        )
    ).scalar()
    assert forced is True


def _reset_role(session):
    session.execute(text("RESET ROLE"))


def _stored(session, test_id, result_id):
    _reset_role(session)
    session.expire_all()
    test_row = session.execute(
        text("SELECT sample_id, review_date FROM tests WHERE id = :id"),
        {"id": test_id},
    ).one()
    result_row = session.execute(
        text("SELECT test_id, reported_result FROM results WHERE id = :id"),
        {"id": result_id},
    ).one()
    return test_row, result_row


def _assert_still_on_original(client, session, world):
    """The reviewed test and its result stay on sample A, including for readers."""
    test_id = world["lab_test"].id
    result_id = world["result"].id
    sample_a = str(world["sample_a"].id)
    sample_b = str(world["sample_b"].id)
    headers = world["actor_headers"]

    before = client.get(f"/tests/{test_id}", headers=headers)
    assert before.status_code == 200, before.text
    assert before.json()["sample_id"] == sample_a
    assert before.json()["review_date"] == REVIEW_DAY.isoformat()

    response = client.patch(
        f"/tests/{test_id}",
        json={"sample_id": sample_b},
        headers=headers,
    )
    assert response.status_code < 500, response.text

    seen = client.get(f"/results/{result_id}", headers=world["dest_headers"])
    if world["dest_headers"] == world["source_headers"]:
        # Same sponsor can open both specimens. The result must still be the
        # one on sample A, not a reviewed result now stored on sample B.
        assert seen.status_code == 200, seen.text
        assert seen.json()["test_id"] == str(test_id)
        assert seen.json()["reported_result"] == REPORTED
    else:
        assert seen.status_code != 200, seen.text
        assert REPORTED not in seen.text

    followed = client.get(f"/tests/{test_id}", headers=headers)
    assert followed.status_code == 200, followed.text
    body = followed.json()
    assert body["sample_id"] == sample_a
    assert body["review_date"] == REVIEW_DAY.isoformat()

    listed_b = client.get(
        f"/tests?sample_id={sample_b}",
        headers=world["dest_headers"],
    )
    assert listed_b.status_code == 200, listed_b.text
    assert all(row["id"] != str(test_id) for row in listed_b.json()["tests"])

    origin = client.get(f"/tests/{test_id}", headers=world["source_headers"])
    assert origin.status_code == 200, origin.text
    assert origin.json()["sample_id"] == sample_a
    assert origin.json()["review_date"] == REVIEW_DAY.isoformat()
    origin_result = client.get(
        f"/results/{result_id}",
        headers=world["source_headers"],
    )
    assert origin_result.status_code == 200, origin_result.text
    assert origin_result.json()["reported_result"] == REPORTED
    assert origin_result.json()["test_id"] == str(test_id)

    listed_a = client.get(
        f"/tests?sample_id={sample_a}",
        headers=world["source_headers"],
    )
    assert listed_a.status_code == 200, listed_a.text
    assert any(row["id"] == str(test_id) for row in listed_a.json()["tests"])

    test_row, result_row = _stored(session, test_id, result_id)
    assert test_row.sample_id == world["sample_a"].id
    assert test_row.review_date == REVIEW_DAY
    assert result_row.test_id == test_id
    assert result_row.reported_result == REPORTED


def test_system_technician_cannot_move_reviewed_test_across_clients(client, db_session):
    """System-client lab technician, test:update, no result:review, other sponsor."""
    world = _world(
        db_session,
        actor_permissions=TECH_PERMISSIONS,
        actor_role_name="Lab Technician",
        cross_client=True,
        actor_on_system=True,
        assign_actor=False,
    )
    perms = set(get_user_permissions(world["actor"], db_session))
    assert "test:update" in perms
    assert "result:review" not in perms
    _enable_shipped_rls(db_session)
    _assert_still_on_original(client, db_session, world)


def test_system_technician_cannot_move_reviewed_test_between_samples(client, db_session):
    """Same sponsor, two specimens. The technician can open both."""
    world = _world(
        db_session,
        actor_permissions=TECH_PERMISSIONS,
        actor_role_name="Lab Technician",
        cross_client=False,
        actor_on_system=True,
        assign_actor=False,
    )
    perms = set(get_user_permissions(world["actor"], db_session))
    assert "test:update" in perms
    assert "result:review" not in perms
    _enable_shipped_rls(db_session)
    _assert_still_on_original(client, db_session, world)


def test_assigned_technician_cannot_move_reviewed_test_to_another_client(
    client, db_session
):
    """Not the system client. Assigned on both projects. Client matches the source only."""
    world = _world(
        db_session,
        actor_permissions=TECH_PERMISSIONS,
        actor_role_name="Lab Technician",
        cross_client=True,
        actor_on_system=False,
        assign_actor=True,
    )
    perms = set(get_user_permissions(world["actor"], db_session))
    assert "test:update" in perms
    assert "result:review" not in perms
    assert world["actor"].client_id != SYSTEM_CLIENT_ID
    _enable_shipped_rls(db_session)
    _assert_still_on_original(client, db_session, world)


def test_reviewer_cannot_move_reviewed_test_onto_another_sample(client, db_session):
    """result:review does not authorize relocating an already reviewed test."""
    world = _world(
        db_session,
        actor_permissions=REVIEWER_PERMISSIONS,
        actor_role_name="Lab Manager",
        cross_client=True,
        actor_on_system=True,
        assign_actor=False,
    )
    perms = set(get_user_permissions(world["actor"], db_session))
    assert "test:update" in perms
    assert "result:review" in perms
    _enable_shipped_rls(db_session)
    _assert_still_on_original(client, db_session, world)


def test_reviewed_test_update_without_a_new_sample_still_saves(client, db_session):
    """A description edit, and sending the current sample id, keep the review."""
    world = _world(
        db_session,
        actor_permissions=TECH_PERMISSIONS,
        actor_role_name="Lab Technician",
        cross_client=True,
        actor_on_system=True,
        assign_actor=False,
    )
    test_id = world["lab_test"].id
    result_id = world["result"].id
    _enable_shipped_rls(db_session)
    headers = world["actor_headers"]

    described = client.patch(
        f"/tests/{test_id}",
        json={"description": "bench note"},
        headers=headers,
    )
    assert described.status_code == 200, described.text
    assert described.json()["sample_id"] == str(world["sample_a"].id)
    assert described.json()["review_date"] == REVIEW_DAY.isoformat()
    assert described.json()["description"] == "bench note"

    same = client.patch(
        f"/tests/{test_id}",
        json={"sample_id": str(world["sample_a"].id)},
        headers=headers,
    )
    assert same.status_code == 200, same.text
    assert same.json()["sample_id"] == str(world["sample_a"].id)
    assert same.json()["review_date"] == REVIEW_DAY.isoformat()

    refused = client.patch(
        f"/tests/{test_id}",
        json={"sample_id": str(world["sample_b"].id)},
        headers=world["dest_headers"],
    )
    assert refused.status_code == 403, refused.text

    test_row, result_row = _stored(db_session, test_id, result_id)
    assert test_row.sample_id == world["sample_a"].id
    assert test_row.review_date == REVIEW_DAY
    assert result_row.test_id == test_id
    assert result_row.reported_result == REPORTED
