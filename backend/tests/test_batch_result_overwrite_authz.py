"""Authorization for POST /results/batch when a result already exists.

Batch entry is gated by result:enter and batch:read. The seeded Lab Technician
role has those permissions and does not have result:update or result:review.
The single-result PATCH path requires result:update. These tests are the
expected lock:

- A caller without result:update cannot replace an existing active replicate-1
  result, reviewed or not.
- A reviewed test (review_date set) or a sample in Reviewed cannot be changed
  unless the caller also holds result:review.
- An allowed correction of a reviewed result clears the review date and moves
  the sample to Testing Complete in the same transaction, and does not rewrite
  entered_by.
- A rejection writes nothing, including a new result that shared the request.
- A test that is not in the batch is not updated.

They fail while POST /results/batch overwrites raw_result, reported_result,
and qualifiers and leaves the review in place.
"""
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from app.core.security import create_access_token, get_password_hash, get_user_permissions
from models.analysis import Analysis, Analyte, AnalysisAnalyte
from models.batch import Batch, BatchContainer
from models.flexible_experiment import LimsRun
from models.container import Container, ContainerType, Contents
from models.project import Project, ProjectUser
from models.result import Result
from models.sample import Sample
from models.test import Test as TestRecord
from models.user import Permission, Role, User, role_permissions
from tests._fk_helpers import get_or_create_list_entry, scratch_entry_id

ORIGINAL_RAW = "7.20"
ORIGINAL_REPORTED = "7.2"
REPLACEMENT_RAW = "8.10"
REPLACEMENT_REPORTED = "8.1"
TEXT_ORIGINAL = "Detected"
TEXT_REPLACEMENT = "Not detected"
ENTRY_DATE = date(2026, 5, 18)
REVIEW_DATE = date(2026, 5, 20)
REQUEST_ENTRY_DATE = "2026-06-02T00:00:00"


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


def _assign(session, project, user, grantor):
    session.add(
        ProjectUser(
            project_id=project.id,
            user_id=user.id,
            granted_by=grantor.id,
        )
    )
    session.flush()


def _scenario(
    db_session,
    owner,
    *,
    data_type="numeric",
    review_date=REVIEW_DATE,
    sample_status_name="Reviewed",
    existing=True,
    extra_unentered_analyte=False,
    extra_fresh_test=False,
):
    """One batch, one sample, and a replicate-1 result the caller will try to replace."""
    suffix = uuid4().hex[:8]
    project = Project(
        name=f"Overwrite project {suffix}",
        description="batch overwrite authz",
        start_date=date(2026, 5, 1),
        client_id=owner.client_id,
        status=scratch_entry_id(db_session),
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(project)
    db_session.flush()

    reviewed_status = get_or_create_list_entry(db_session, "sample_status", "Reviewed")
    testing_complete = get_or_create_list_entry(
        db_session, "sample_status", "Testing Complete"
    )
    reported_status = get_or_create_list_entry(db_session, "sample_status", "Reported")
    sample_statuses = {
        "Reviewed": reviewed_status,
        "Testing Complete": testing_complete,
        "Reported": reported_status,
    }
    sample_status = sample_statuses[sample_status_name]
    complete_status = get_or_create_list_entry(db_session, "test_status", "Complete")
    in_process_status = get_or_create_list_entry(db_session, "test_status", "In Process")
    batch_status = get_or_create_list_entry(db_session, "batch_status", "Created")
    original_qualifier = get_or_create_list_entry(
        db_session, "result_qualifiers", f"Original-{suffix}"
    )
    replacement_qualifier = get_or_create_list_entry(
        db_session, "result_qualifiers", f"Replacement-{suffix}"
    )

    container_type = ContainerType(
        name=f"Tube {suffix}",
        description="tube",
        rows=1,
        columns=1,
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(container_type)
    db_session.flush()
    container = Container(
        name=f"Container {suffix}",
        description="container",
        type_id=container_type.id,
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(container)
    db_session.flush()

    sample = Sample(
        name=f"SAMPLE-{suffix}",
        description="reviewed sample",
        project_id=project.id,
        sample_type=scratch_entry_id(db_session),
        status=sample_status.id,
        matrix=scratch_entry_id(db_session),
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(sample)
    db_session.flush()
    db_session.add(Contents(container_id=container.id, sample_id=sample.id))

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
    db_session.add_all([analysis, analyte])
    db_session.flush()
    low = 0.0 if data_type == "numeric" else None
    high = 14.0 if data_type == "numeric" else None
    db_session.add(
        AnalysisAnalyte(
            analysis_id=analysis.id,
            analyte_id=analyte.id,
            data_type=data_type,
            low_value=low,
            high_value=high,
            significant_figures=2 if data_type == "numeric" else None,
            is_required=True,
            reported_name="Analyte",
            display_order=1,
        )
    )

    extra_analyte = None
    if extra_unentered_analyte:
        extra_analyte = Analyte(
            name=f"Note {suffix}",
            description="text note",
            created_by=owner.id,
            modified_by=owner.id,
        )
        db_session.add(extra_analyte)
        db_session.flush()
        db_session.add(
            AnalysisAnalyte(
                analysis_id=analysis.id,
                analyte_id=extra_analyte.id,
                data_type="text",
                is_required=False,
                reported_name="Note",
                display_order=2,
            )
        )

    # Results are entered on a LIMS run (tests.lims_run_id). The run lets
    # these checks reach the review lock instead of the run requirement.
    run = LimsRun(
        name=f"Run {suffix}",
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(run)
    db_session.flush()

    test = TestRecord(
        name=f"Test {suffix}",
        description="reviewed test",
        sample_id=sample.id,
        analysis_id=analysis.id,
        status=complete_status.id,
        review_date=review_date,
        lims_run_id=run.id,
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(test)
    db_session.flush()

    fresh_test = None
    fresh_analyte = None
    if extra_fresh_test:
        fresh_analysis = Analysis(
            name=f"Fresh analysis {suffix}",
            description="unreviewed",
            created_by=owner.id,
            modified_by=owner.id,
        )
        fresh_analyte = Analyte(
            name=f"Fresh analyte {suffix}",
            description="unreviewed analyte",
            created_by=owner.id,
            modified_by=owner.id,
        )
        db_session.add_all([fresh_analysis, fresh_analyte])
        db_session.flush()
        db_session.add(
            AnalysisAnalyte(
                analysis_id=fresh_analysis.id,
                analyte_id=fresh_analyte.id,
                data_type="text",
                is_required=True,
                reported_name="Fresh",
                display_order=1,
            )
        )
        fresh_test = TestRecord(
            name=f"Fresh test {suffix}",
            description="not reviewed",
            sample_id=sample.id,
            analysis_id=fresh_analysis.id,
            status=in_process_status.id,
            review_date=None,
            lims_run_id=run.id,
            created_by=owner.id,
            modified_by=owner.id,
        )
        db_session.add(fresh_test)
        db_session.flush()

    batch = Batch(
        name=f"Batch {suffix}",
        description="batch",
        status=batch_status.id,
        created_by=owner.id,
        modified_by=owner.id,
    )
    db_session.add(batch)
    db_session.flush()
    db_session.add(BatchContainer(batch_id=batch.id, container_id=container.id))

    result = None
    original_raw = ORIGINAL_RAW if data_type == "numeric" else TEXT_ORIGINAL
    original_reported = ORIGINAL_REPORTED if data_type == "numeric" else TEXT_ORIGINAL
    if existing:
        result = Result(
            test_id=test.id,
            analyte_id=analyte.id,
            raw_result=original_raw,
            reported_result=original_reported,
            qualifiers=original_qualifier.id,
            entry_date=ENTRY_DATE,
            entered_by=owner.id,
            created_by=owner.id,
            modified_by=owner.id,
            replicate=1,
            active=True,
        )
        db_session.add(result)
        db_session.flush()

    db_session.commit()
    return SimpleNamespace(
        expected_review_date=review_date,
        expected_sample_status_id=sample_status.id,
        project=project,
        sample=sample,
        test=test,
        analyte=analyte,
        result=result,
        batch=batch,
        original_qualifier=original_qualifier,
        replacement_qualifier=replacement_qualifier,
        reviewed_status=reviewed_status,
        testing_complete=testing_complete,
        extra_analyte=extra_analyte,
        fresh_test=fresh_test,
        fresh_analyte=fresh_analyte,
        original_raw=original_raw,
        original_reported=original_reported,
        data_type=data_type,
    )


def _replacement(data_type):
    if data_type == "numeric":
        return REPLACEMENT_RAW, REPLACEMENT_REPORTED
    return TEXT_REPLACEMENT, TEXT_REPLACEMENT


def _payload(world, *, raw, reported, include_fresh=False, include_extra=False):
    analyte_results = [
        {
            "analyte_id": str(world.analyte.id),
            "raw_result": raw,
            "reported_result": reported,
            "qualifiers": str(world.replacement_qualifier.id),
        }
    ]
    results = []
    if include_fresh and world.fresh_test is not None:
        results.append(
            {
                "test_id": str(world.fresh_test.id),
                "entry_date": REQUEST_ENTRY_DATE,
                "analyte_results": [
                    {
                        "analyte_id": str(world.fresh_analyte.id),
                        "raw_result": "new-row",
                        "reported_result": "new-row",
                    }
                ],
            }
        )
    if include_extra and world.extra_analyte is not None:
        analyte_results.insert(
            0,
            {
                "analyte_id": str(world.extra_analyte.id),
                "raw_result": "sibling-note",
                "reported_result": "sibling-note",
            },
        )
    results.append(
        {
            "test_id": str(world.test.id),
            "entry_date": REQUEST_ENTRY_DATE,
            "analyte_results": analyte_results,
        }
    )
    return {"batch_id": str(world.batch.id), "results": results}


def _reload(db_session, world):
    db_session.expire_all()
    result = None
    if world.result is not None:
        result = db_session.get(Result, world.result.id)
    test = db_session.get(TestRecord, world.test.id)
    sample = db_session.get(Sample, world.sample.id)
    return result, test, sample


def _active_results(db_session, test_id, analyte_id=None):
    query = db_session.query(Result).filter(
        Result.test_id == test_id,
        Result.active == True,  # noqa: E712
    )
    if analyte_id is not None:
        query = query.filter(Result.analyte_id == analyte_id)
    return query.all()


def _assert_unchanged(response, db_session, world, owner):
    result, test, sample = _reload(db_session, world)
    detail = (
        f"status={response.status_code} body={response.text[:800]} "
        f"raw={getattr(result, 'raw_result', None)!r} "
        f"reported={getattr(result, 'reported_result', None)!r} "
        f"qualifiers={getattr(result, 'qualifiers', None)} "
        f"entered_by={getattr(result, 'entered_by', None)} "
        f"modified_by={getattr(result, 'modified_by', None)} "
        f"entry_date={getattr(result, 'entry_date', None)} "
        f"review_date={test.review_date} sample_status={sample.status}"
    )
    assert response.status_code == 403, detail
    assert result is not None, detail
    assert result.raw_result == world.original_raw, detail
    assert result.reported_result == world.original_reported, detail
    assert result.qualifiers == world.original_qualifier.id, detail
    assert result.entered_by == owner.id, detail
    assert result.modified_by == owner.id, detail
    assert result.entry_date == ENTRY_DATE, detail
    assert test.review_date == world.expected_review_date, detail
    assert sample.status == world.expected_sample_status_id, detail
    assert len(_active_results(db_session, world.test.id, world.analyte.id)) == 1, detail


def test_seeded_lab_technician_permissions_match_the_attack(db_session, test_org):
    """The role the attack uses is result:enter and batch:read, not update or review.

    Mirrors 0004 Lab Technician grants plus 0008 batch:read. result:update is
    granted only to Administrator and Lab Manager (0032). result:review is not
    on the Lab Technician role (0004).
    """
    role = _role(
        db_session,
        f"Lab Technician {uuid4().hex[:8]}",
        ["result:enter", "batch:read", "result:read"],
    )
    user = _user(db_session, test_org, role, "tech-perms")
    names = set(get_user_permissions(user, db_session))
    assert names == {"result:enter", "batch:read", "result:read"}
    assert "result:update" not in names
    assert "result:review" not in names


def _acting_user(db_session, test_org, perm_names, username, role_label):
    role = _role(db_session, f"{role_label} {uuid4().hex[:8]}", perm_names)
    user = _user(db_session, test_org, role, username)
    return user, role_label


def test_technician_cannot_overwrite_reviewed_in_range_numeric_result(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(db_session, analyst, data_type="numeric")
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-numeric",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    assert "result:update" not in set(get_user_permissions(tech, db_session))
    assert "result:review" not in set(get_user_permissions(tech, db_session))

    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(tech, label),
    )
    _assert_unchanged(response, db_session, world, analyst)


def test_technician_single_result_patch_requires_result_update(
    client, db_session, test_org, test_admin_user
):
    """PATCH /results/{id} is the path that already requires result:update."""
    analyst = test_admin_user
    world = _scenario(db_session, analyst, data_type="numeric")
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-patch",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    patch = client.patch(
        f"/results/{world.result.id}",
        json={"raw_result": raw, "reported_result": reported},
        headers=_headers(tech, label),
    )
    _assert_unchanged(patch, db_session, world, analyst)


def test_technician_cannot_overwrite_reviewed_text_result_or_qualifier(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(db_session, analyst, data_type="text")
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-text",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()

    response = client.post(
        "/results/batch",
        json=_payload(world, raw=TEXT_REPLACEMENT, reported=TEXT_REPLACEMENT),
        headers=_headers(tech, label),
    )
    _assert_unchanged(response, db_session, world, analyst)


def test_technician_cannot_overwrite_unreviewed_existing_result(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(
        db_session,
        analyst,
        data_type="numeric",
        review_date=None,
        sample_status_name="Testing Complete",
    )
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-open",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()

    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(tech, label),
    )
    result, test, sample = _reload(db_session, world)
    detail = (
        f"status={response.status_code} raw={result.raw_result!r} "
        f"body={response.text[:500]}"
    )
    assert response.status_code == 403, detail
    assert result.raw_result == ORIGINAL_RAW, detail
    assert result.reported_result == ORIGINAL_REPORTED, detail
    assert result.entered_by == analyst.id, detail
    assert result.modified_by == analyst.id, detail
    assert test.review_date is None, detail
    assert sample.status == world.testing_complete.id, detail


def test_review_date_locks_result_when_sample_is_not_reviewed(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(
        db_session,
        analyst,
        review_date=REVIEW_DATE,
        sample_status_name="Testing Complete",
    )
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-review-date",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(tech, label),
    )
    result, test, sample = _reload(db_session, world)
    assert response.status_code == 403, response.text
    assert result.raw_result == ORIGINAL_RAW
    assert test.review_date == REVIEW_DATE
    assert sample.status == world.testing_complete.id


def test_reviewed_sample_locks_result_when_review_date_is_empty(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(
        db_session,
        analyst,
        review_date=None,
        sample_status_name="Reviewed",
    )
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-sample-reviewed",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(tech, label),
    )
    result, test, sample = _reload(db_session, world)
    assert response.status_code == 403, response.text
    assert result.raw_result == ORIGINAL_RAW
    assert test.review_date is None
    assert sample.status == world.reviewed_status.id


def test_rejection_does_not_insert_a_sibling_result_in_the_same_request(
    client, db_session, test_org, test_admin_user
):
    """The new analyte is listed first. A check of only that row must not commit it."""
    analyst = test_admin_user
    world = _scenario(
        db_session,
        analyst,
        extra_unentered_analyte=True,
        extra_fresh_test=True,
    )
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-sibling",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(
            world,
            raw=raw,
            reported=reported,
            include_fresh=True,
            include_extra=True,
        ),
        headers=_headers(tech, label),
    )
    db_session.expire_all()
    result = db_session.get(Result, world.result.id)
    assert response.status_code == 403, response.text
    assert result.raw_result == ORIGINAL_RAW
    assert result.qualifiers == world.original_qualifier.id
    assert _active_results(db_session, world.test.id, world.extra_analyte.id) == []
    assert _active_results(db_session, world.fresh_test.id) == []


def test_result_update_without_review_cannot_change_a_reviewed_result(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(db_session, analyst)
    editor, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read", "result:update"],
        "editor-no-review",
        "Result editor",
    )
    _assign(db_session, world.project, editor, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(editor, label),
    )
    result, test, sample = _reload(db_session, world)
    detail = f"status={response.status_code} raw={result.raw_result!r} review={test.review_date}"
    assert response.status_code == 403, detail
    assert result.raw_result == ORIGINAL_RAW, detail
    assert result.entered_by == analyst.id, detail
    assert test.review_date == REVIEW_DATE, detail
    assert sample.status == world.reviewed_status.id, detail


def test_reviewer_correction_clears_review_in_the_same_transaction(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(db_session, analyst, data_type="text")
    reviewer, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read", "result:update", "result:review"],
        "reviewer",
        "Lab Manager",
    )
    _assign(db_session, world.project, reviewer, analyst)
    db_session.commit()
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=TEXT_REPLACEMENT, reported=TEXT_REPLACEMENT),
        headers=_headers(reviewer, label),
    )
    result, test, sample = _reload(db_session, world)
    detail = (
        f"status={response.status_code} raw={result.raw_result!r} "
        f"review_date={test.review_date} sample_status={sample.status} "
        f"entered_by={result.entered_by} modified_by={result.modified_by} "
        f"body={response.text[:500]}"
    )
    assert response.status_code == 200, detail
    assert result.raw_result == TEXT_REPLACEMENT, detail
    assert result.reported_result == TEXT_REPLACEMENT, detail
    assert result.qualifiers == world.replacement_qualifier.id, detail
    assert result.entered_by == analyst.id, detail
    assert result.modified_by == reviewer.id, detail
    assert test.review_date is None, detail
    assert sample.status == world.testing_complete.id, detail
    assert len(_active_results(db_session, world.test.id, world.analyte.id)) == 1, detail


def test_result_update_can_replace_an_unreviewed_result(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(
        db_session,
        analyst,
        review_date=None,
        sample_status_name="Testing Complete",
    )
    editor, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read", "result:update"],
        "editor-open",
        "Result editor",
    )
    _assign(db_session, world.project, editor, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(editor, label),
    )
    result, test, sample = _reload(db_session, world)
    assert response.status_code == 200, response.text
    assert result.raw_result == raw
    assert result.reported_result == reported
    assert result.qualifiers == world.replacement_qualifier.id
    assert result.entered_by == analyst.id
    assert result.modified_by == editor.id
    assert test.review_date is None
    assert sample.status == world.testing_complete.id
    assert len(_active_results(db_session, world.test.id, world.analyte.id)) == 1


def test_technician_can_enter_a_new_unreviewed_result(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(
        db_session,
        analyst,
        existing=False,
        review_date=None,
        sample_status_name="Testing Complete",
    )
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-new",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(tech, label),
    )
    db_session.expire_all()
    rows = _active_results(db_session, world.test.id, world.analyte.id)
    assert response.status_code == 200, response.text
    assert len(rows) == 1
    assert rows[0].raw_result == raw
    assert rows[0].reported_result == reported
    assert rows[0].entered_by == tech.id
    test = db_session.get(TestRecord, world.test.id)
    sample = db_session.get(Sample, world.sample.id)
    assert test.review_date is None
    assert sample.status == world.testing_complete.id


def test_caller_without_result_enter_cannot_write_the_batch(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(db_session, analyst)
    reader, label = _acting_user(
        db_session,
        test_org,
        ["batch:read", "result:read"],
        "reader",
        "Client",
    )
    _assign(db_session, world.project, reader, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
        headers=_headers(reader, label),
    )
    _assert_unchanged(response, db_session, world, analyst)


def test_test_outside_the_batch_is_not_the_authorized_object(
    client, db_session, test_org, test_admin_user
):
    """Batch membership is the object check. A second test's id must not be written."""
    analyst = test_admin_user
    world = _scenario(db_session, analyst)
    other = _scenario(db_session, analyst)
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read", "result:update", "result:review"],
        "tech-scope",
        "Lab Manager",
    )
    _assign(db_session, world.project, tech, analyst)
    _assign(db_session, other.project, tech, analyst)
    db_session.commit()
    raw, reported = _replacement("numeric")
    payload = _payload(world, raw=raw, reported=reported)
    payload["results"].append(
        {
            "test_id": str(other.test.id),
            "analyte_results": [
                {
                    "analyte_id": str(other.analyte.id),
                    "raw_result": raw,
                    "reported_result": reported,
                    "qualifiers": str(other.replacement_qualifier.id),
                }
            ],
        }
    )
    response = client.post(
        "/results/batch",
        json=payload,
        headers=_headers(tech, label),
    )
    db_session.expire_all()
    kept = db_session.get(Result, world.result.id)
    outsider = db_session.get(Result, other.result.id)
    assert response.status_code == 400, response.text
    assert kept.raw_result == ORIGINAL_RAW
    assert outsider.raw_result == ORIGINAL_RAW
    assert outsider.qualifiers == other.original_qualifier.id
    assert db_session.get(TestRecord, other.test.id).review_date == REVIEW_DATE
    assert db_session.get(Sample, other.sample.id).status == other.reviewed_status.id


def test_out_of_range_value_does_not_overwrite_a_reviewed_result(
    client, db_session, test_org, test_admin_user
):
    analyst = test_admin_user
    world = _scenario(db_session, analyst, data_type="numeric")
    tech, label = _acting_user(
        db_session,
        test_org,
        ["result:enter", "batch:read"],
        "tech-range",
        "Lab Technician",
    )
    _assign(db_session, world.project, tech, analyst)
    db_session.commit()
    response = client.post(
        "/results/batch",
        json=_payload(world, raw="99.0", reported="99.0"),
        headers=_headers(tech, label),
    )
    result, test, _sample = _reload(db_session, world)
    assert response.status_code == 400, response.text
    assert result.raw_result == ORIGINAL_RAW
    assert test.review_date == REVIEW_DATE


def test_unauthenticated_batch_entry_does_not_change_a_reviewed_result(
    client, db_session, test_admin_user
):
    world = _scenario(db_session, test_admin_user)
    raw, reported = _replacement("numeric")
    response = client.post(
        "/results/batch",
        json=_payload(world, raw=raw, reported=reported),
    )
    result, test, sample = _reload(db_session, world)
    assert response.status_code == 401, response.text
    assert result.raw_result == ORIGINAL_RAW
    assert test.review_date == REVIEW_DATE
    assert sample.status == world.reviewed_status.id
