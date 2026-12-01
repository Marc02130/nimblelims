"""Spreadsheet formula text must be neutralized before it is written to a CSV.

These tests fail while the export copies stored text into cells unchanged.
A value whose first character is ``=``, ``+``, ``-``, or ``@`` has to be
written with a leading single quote so a spreadsheet treats the cell as text.
Stored values stay unchanged; only the CSV download is neutralized.

The quote prefix is the text marker Excel documents: input that starts with a
single quotation mark is stored as text and is not evaluated.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash
from models.container import ContainerType
from models.flexible_experiment import DataParser, ParserAnalysis, RobotWorklistConfig
from models.instrument import Instrument
from models.list import List, ListEntry
from models.project import Project, ProjectUser
from models.sample import Sample
from models.user import Permission, Role, User, role_permissions

FORMULA_PREFIXES = ("=", "+", "-", "@")
PLATE_READER_TYPE_ID = "a1000001-0002-4001-8001-000000000001"

# Placeholder only. The tests mint tokens directly and never send this value.
_PLACEHOLDER_PASSWORD = "placeholder-password"


def _spreadsheet_text(original: str) -> str:
    if original[:1] in FORMULA_PREFIXES:
        return "'" + original
    return original


def _assert_csv_cell(actual: str | None, original: str | None, *, column: str) -> None:
    if original is None:
        assert actual in (None, ""), column
        return
    assert actual == _spreadsheet_text(original), (
        f"{column}: csv cell {actual!r} is not the neutralized form of {original!r}"
    )


def _auth(db: Session, user: User) -> dict[str, str]:
    permissions = (
        db.query(Permission.name)
        .join(role_permissions, Permission.id == role_permissions.c.permission_id)
        .filter(role_permissions.c.role_id == user.role_id)
        .all()
    )
    token = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": user.role.name,
            "permissions": [row[0] for row in permissions],
            "pwd_epoch": int(getattr(user, "password_epoch", 0) or 0),
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _grant(db: Session, role: Role, names: list[str]) -> None:
    for name in names:
        perm = db.query(Permission).filter(Permission.name == name).one_or_none()
        if perm is None:
            perm = Permission(name=name, description=name)
            db.add(perm)
            db.flush()
        exists = db.execute(
            role_permissions.select().where(
                role_permissions.c.role_id == role.id,
                role_permissions.c.permission_id == perm.id,
            )
        ).first()
        if exists is None:
            db.execute(
                role_permissions.insert().values(
                    role_id=role.id, permission_id=perm.id
                )
            )


def _lab_user(db: Session, org_id, username: str) -> User:
    role = db.query(Role).filter(Role.name == "Lab Technician").one_or_none()
    if role is None:
        role = Role(name="Lab Technician", description="Bench user")
        db.add(role)
        db.flush()
    _grant(db, role, ["experiment:manage", "sample:read"])
    user = User(
        name=username,
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(_PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=org_id,
        must_change_password=False,
    )
    db.add(user)
    db.flush()
    return user


def _csv_dicts(body: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(body)))


def _create_text_field(client: TestClient, headers: dict, suffix: str, display_name: str) -> str:
    response = client.post(
        "/admin/fields",
        json={
            "entity_type": "experiment",
            "name": f"note{suffix}",
            "display_name": display_name,
            "data_type": "text",
            "is_materialized_column": False,
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


@pytest.fixture
def admin_headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


def test_entry_csv_export_neutralizes_formula_text(
    client: TestClient,
    admin_headers: dict,
    db_session: Session,
    test_admin_user,
    test_org,
):
    """A colleague downloads entry text another user stored, including every formula prefix."""
    suffix = uuid4().hex[:8]
    author = _lab_user(db_session, test_org.id, f"author-{suffix}")
    reader = _lab_user(db_session, test_org.id, f"reader-{suffix}")
    db_session.commit()
    assert author.id != reader.id
    assert author.id != test_admin_user.id

    experiment_name = f"=Exp-{suffix}"
    entry_name = f"+Notes-{suffix}"
    formula_label = f"@Label-{suffix}"
    safe_label = f"Safe-{suffix}"
    payloads = {
        "eq": "=1+1",
        "plus": "+2+2",
        "minus": "-3+3",
        "at": "@SUM(1)",
        "comma": '=1+1,"x"',
        "safe": f"plain-{suffix}",
    }
    labels = {
        "eq": formula_label,
        "plus": safe_label,
        "minus": safe_label,
        "at": safe_label,
        "comma": safe_label,
        "safe": safe_label,
    }

    template = client.post(
        "/v1/experiment-templates",
        json={
            "name": f"Tpl {suffix}",
            "template_definition": {
                "experiment_name": "Formula export",
                "protocol_steps": ["a"],
                "transfer_steps": [],
                "result_columns": [],
                "mandatory_review_count": 0,
                "entries": [],
            },
        },
        headers=admin_headers,
    )
    assert template.status_code == 201, template.text

    experiment = client.post(
        "/v1/experiments",
        json={
            "name": experiment_name,
            "experiment_template_id": template.json()["id"],
        },
        headers=admin_headers,
    )
    assert experiment.status_code == 201, experiment.text
    experiment_id = experiment.json()["id"]

    field_ids = {
        key: _create_text_field(client, admin_headers, f"{suffix}{key}", labels[key])
        for key in payloads
    }
    entry = client.post(
        f"/v1/experiments/{experiment_id}/entries",
        json={
            "experiment_id": experiment_id,
            "entry_type": "experiment_data",
            "name": entry_name,
            "fields": [
                {"field_definition_id": field_id, "sort_order": index}
                for index, field_id in enumerate(field_ids.values())
            ],
        },
        headers=_auth(db_session, author),
    )
    assert entry.status_code == 201, entry.text
    entry_id = entry.json()["id"]

    saved = client.put(
        f"/v1/entries/{entry_id}/values",
        json={
            "values": [
                {"field_definition_id": field_ids[key], "value_text": text}
                for key, text in payloads.items()
            ]
        },
        headers=_auth(db_session, author),
    )
    assert saved.status_code == 200, saved.text
    stored = {row["field_definition_id"]: row["value_text"] for row in saved.json()}
    for key, text in payloads.items():
        assert stored[field_ids[key]] == text

    as_json = client.get(f"/v1/entries/{entry_id}/export", headers=_auth(db_session, reader))
    assert as_json.status_code == 200, as_json.text
    json_by_field = {row["field_definition_id"]: row for row in as_json.json()["rows"]}
    for key, text in payloads.items():
        assert json_by_field[field_ids[key]]["value_text"] == text
        assert json_by_field[field_ids[key]]["display_value"] == text

    downloaded = client.get(
        f"/v1/entries/{entry_id}/export",
        params={"format": "csv"},
        headers=_auth(db_session, reader),
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"].startswith("text/csv")
    assert "attachment;" in downloaded.headers.get("content-disposition", "")
    assert downloaded.headers["content-disposition"].endswith('.csv"') or (
        ".csv" in downloaded.headers["content-disposition"]
    )

    rows = _csv_dicts(downloaded.text)
    by_field = {row["field_definition_id"]: row for row in rows}
    assert set(by_field) == set(field_ids.values())
    for key, text in payloads.items():
        row = by_field[field_ids[key]]
        _assert_csv_cell(row["experiment_name"], experiment_name, column="experiment_name")
        _assert_csv_cell(row["entry_name"], entry_name, column="entry_name")
        _assert_csv_cell(row["field_display_name"], labels[key], column="field_display_name")
        _assert_csv_cell(row["value_text"], text, column="value_text")
        _assert_csv_cell(row["display_value"], text, column="display_value")
        assert row["client_sample_id"] in ("", None)


def test_sample_scoped_csv_export_neutralizes_client_sample_id_and_list_names(
    client: TestClient,
    admin_headers: dict,
    db_session: Session,
    test_admin_user,
    test_user,
    test_org,
):
    """sample:create stores a formula client id; a different user downloads the entry CSV."""
    suffix = uuid4().hex[:8]
    reader = _lab_user(db_session, test_org.id, f"reader-{suffix}")
    client_sample_id = f"=SID-{suffix}"
    type_name = f"+Type-{suffix}"
    choice_name = f"-Choice-{suffix}"
    note = f"@note-{suffix}"
    experiment_name = f"Cohort-{suffix}"
    entry_name = f"Measurements-{suffix}"

    status_list = List(name=f"Sample Status {suffix}", description="statuses")
    type_list = List(name=f"Sample Type {suffix}", description="types")
    choice_list = List(name=f"Choices {suffix}", description="choices")
    db_session.add_all([status_list, type_list, choice_list])
    db_session.flush()
    available = ListEntry(list_id=status_list.id, name="Available for Testing")
    sample_type = ListEntry(list_id=type_list.id, name=type_name)
    choice = ListEntry(list_id=choice_list.id, name=choice_name)
    db_session.add_all([available, sample_type, choice])
    tube = ContainerType(
        name=f"Tube-{suffix}",
        rows=1,
        columns=1,
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add(tube)
    db_session.flush()
    project = Project(
        name=f"Proj-{suffix}",
        client_id=test_org.id,
        status=available.id,
        start_date=datetime.utcnow(),
        due_date=datetime.utcnow() + timedelta(days=7),
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add(project)
    db_session.flush()
    db_session.add(ProjectUser(project_id=project.id, user_id=test_user.id))
    db_session.commit()

    assert test_user.id != reader.id
    sample_creator = _auth(db_session, test_user)
    received = client.post(
        "/samples/receive",
        json={
            "container_barcode": f"BC-{suffix}",
            "sample_type": str(sample_type.id),
            "project_id": str(project.id),
            "container_type_id": str(tube.id),
            "analysis_ids": [],
            "client_sample_id": client_sample_id,
        },
        headers=sample_creator,
    )
    assert received.status_code == 201, received.text
    sample_id = received.json()["sample_id"]
    stored = db_session.query(Sample).filter(Sample.id == sample_id).one()
    assert stored.client_sample_id == client_sample_id
    assert stored.created_by == test_user.id

    template = client.post(
        "/v1/experiment-templates",
        json={
            "name": f"Tpl cohort {suffix}",
            "template_definition": {
                "experiment_name": "Cohort",
                "protocol_steps": [],
                "transfer_steps": [],
                "result_columns": [],
                "mandatory_review_count": 0,
                "entries": [],
            },
        },
        headers=admin_headers,
    )
    assert template.status_code == 201, template.text
    experiment = client.post(
        "/v1/experiments",
        json={
            "name": experiment_name,
            "experiment_template_id": template.json()["id"],
        },
        headers=admin_headers,
    )
    assert experiment.status_code == 201, experiment.text
    experiment_id = experiment.json()["id"]
    started = client.post(
        f"/v1/experiments/{experiment_id}/start",
        json={"sample_ids": [sample_id], "set_started_at": False},
        headers=admin_headers,
    )
    assert started.status_code == 200, started.text

    note_field = _create_text_field(client, admin_headers, f"{suffix}note", f"Note-{suffix}")
    list_field = client.post(
        "/admin/fields",
        json={
            "entity_type": "experiment",
            "name": f"choice{suffix}",
            "display_name": f"Choice-{suffix}",
            "data_type": "list",
            "source_list_id": str(choice_list.id),
            "is_materialized_column": False,
        },
        headers=admin_headers,
    )
    assert list_field.status_code == 201, list_field.text
    list_field_id = list_field.json()["id"]

    entry = client.post(
        f"/v1/experiments/{experiment_id}/entries",
        json={
            "experiment_id": experiment_id,
            "entry_type": "experiment_sample_data",
            "name": entry_name,
            "config": {"sample_columns": ["client_sample_id", "sample_type"]},
            "fields": [
                {"field_definition_id": note_field, "sort_order": 0},
                {"field_definition_id": list_field_id, "sort_order": 1},
            ],
        },
        headers=admin_headers,
    )
    assert entry.status_code == 201, entry.text
    entry_id = entry.json()["id"]
    saved = client.put(
        f"/v1/entries/{entry_id}/values",
        json={
            "values": [
                {
                    "field_definition_id": note_field,
                    "sample_id": sample_id,
                    "value_text": note,
                },
                {
                    "field_definition_id": list_field_id,
                    "sample_id": sample_id,
                    "value_list_entry_id": str(choice.id),
                },
            ]
        },
        headers=admin_headers,
    )
    assert saved.status_code == 200, saved.text

    downloaded = client.get(
        f"/v1/entries/{entry_id}/export",
        params={"format": "csv"},
        headers=_auth(db_session, reader),
    )
    assert downloaded.status_code == 200, downloaded.text
    rows = _csv_dicts(downloaded.text)
    assert rows, downloaded.text
    for row in rows:
        _assert_csv_cell(row["client_sample_id"], client_sample_id, column="client_sample_id")
        _assert_csv_cell(row["experiment_name"], experiment_name, column="experiment_name")
        _assert_csv_cell(row["entry_name"], entry_name, column="entry_name")
        assert row["sample_id"] == sample_id

    by_name = {row["field_name"]: row for row in rows}
    client_row = by_name["client_sample_id"]
    _assert_csv_cell(client_row["value_text"], client_sample_id, column="value_text")
    _assert_csv_cell(client_row["display_value"], client_sample_id, column="display_value")

    type_row = by_name["sample_type"]
    _assert_csv_cell(type_row["display_value"], type_name, column="display_value")
    assert type_row["value_text"] in ("", None)

    note_row = by_name[note_field]
    _assert_csv_cell(note_row["value_text"], note, column="value_text")
    _assert_csv_cell(note_row["display_value"], note, column="display_value")

    choice_row = by_name[list_field_id]
    _assert_csv_cell(choice_row["value_list_entry_name"], choice_name, column="value_list_entry_name")
    _assert_csv_cell(choice_row["display_value"], choice_name, column="display_value")
    assert choice_row["value_text"] in ("", None)


def test_worklist_csv_neutralizes_imported_formula_text(
    client: TestClient,
    admin_headers: dict,
    db_session: Session,
    test_org,
    run_analysis_id: str,
    cohort_sample_id: str,
):
    """Instrument text another user imported is copied into the robot worklist CSV."""
    suffix = uuid4().hex[:8]
    uploader = _lab_user(db_session, test_org.id, f"upload-{suffix}")
    reader = _lab_user(db_session, test_org.id, f"robot-{suffix}")
    db_session.commit()
    assert uploader.id != reader.id

    source = f"=A1-{suffix}"
    dest = f"+B1-{suffix}"
    volume = f"@V-{suffix}"
    safe_source = f"A2-{suffix}"
    safe_dest = f"B2-{suffix}"
    safe_volume = "10"

    template = client.post(
        "/v1/experiment-templates",
        json={
            "name": f"Worklist {suffix}",
            "template_definition": {
                "experiment_name": "Worklist",
                "protocol_steps": ["read"],
                "transfer_steps": [],
                "result_columns": [],
                "mandatory_review_count": 0,
                "entries": [
                    {
                        "entry_type": "instrument",
                        "predefined_entry_key": "instruments",
                        "name": "Instruments",
                        "config": {
                            "slots": [
                                {
                                    "key": "run_import",
                                    "label": "Import instrument",
                                    "instrument_type_id": PLATE_READER_TYPE_ID,
                                    "required": True,
                                    "run_import": True,
                                }
                            ]
                        },
                    }
                ],
            },
        },
        headers=admin_headers,
    )
    assert template.status_code == 201, template.text
    template_id = template.json()["id"]

    instrument = Instrument(
        name=f"PR-{suffix}",
        instrument_type_id=PLATE_READER_TYPE_ID,
        status="in_service",
    )
    db_session.add(instrument)
    db_session.flush()
    parser = DataParser(
        name=f"Parser-{suffix}",
        parser_config={
            "columns": [
                {"source_col": "Source", "field_name": "source_well", "data_type": "string"},
                {"source_col": "Dest", "field_name": "dest_well", "data_type": "string"},
                {"source_col": "Volume", "field_name": "volume", "data_type": "string"},
            ],
            "skip_rows": 0,
        },
        instrument_id=instrument.id,
        version_group_id=uuid4(),
        version=1,
        active=True,
    )
    db_session.add(parser)
    db_session.flush()
    db_session.add(
        ParserAnalysis(parser_id=parser.id, analysis_id=run_analysis_id, is_default=True)
    )
    db_session.add(
        RobotWorklistConfig(
            experiment_template_id=template_id,
            name=f"Robot-{suffix}",
            worklist_config={
                "steps": [
                    {
                        "step": 1,
                        "source_plate": "stock",
                        "source_well_col": "source_well",
                        "dest_plate": "assay",
                        "dest_well_col": "dest_well",
                        "volume_col": "volume",
                    }
                ]
            },
        )
    )
    db_session.commit()

    created = client.post(
        "/v1/lims-runs",
        json={
            "name": f"Run-{suffix}",
            "experiment_template_id": template_id,
            "analysis_id": run_analysis_id,
        },
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    started = client.patch(
        f"/v1/lims-runs/{run_id}/start",
        json={"sample_ids": [cohort_sample_id]},
        headers=admin_headers,
    )
    assert started.status_code == 200, started.text

    file_body = (
        "Source,Dest,Volume\n"
        f"{source},{dest},{volume}\n"
        f"{safe_source},{safe_dest},{safe_volume}\n"
    ).encode()
    imported = client.post(
        f"/v1/lims-runs/{run_id}/import-file",
        files={"file": ("plate.csv", file_body, "text/csv")},
        data={"instrument_id": str(instrument.id)},
        headers=_auth(db_session, uploader),
    )
    assert imported.status_code == 200, imported.text

    downloaded = client.get(
        f"/v1/lims-runs/{run_id}/worklist",
        headers=_auth(db_session, reader),
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.headers["content-type"].startswith("text/csv")
    rows = _csv_dicts(downloaded.text)
    assert len(rows) == 2, downloaded.text
    _assert_csv_cell(rows[0]["source_well"], source, column="source_well")
    _assert_csv_cell(rows[0]["dest_well"], dest, column="dest_well")
    _assert_csv_cell(rows[0]["volume"], volume, column="volume")
    _assert_csv_cell(rows[1]["source_well"], safe_source, column="source_well")
    _assert_csv_cell(rows[1]["dest_well"], safe_dest, column="dest_well")
    _assert_csv_cell(rows[1]["volume"], safe_volume, column="volume")
