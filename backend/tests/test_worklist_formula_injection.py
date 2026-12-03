"""Worklist spreadsheet-formula injection.

These tests are the spec for the robot worklist download. They fail while
imported text that starts with a spreadsheet formula prefix is copied into
the CSV a colleague opens, and they pass once every worklist cell is
neutralized and a non-numeric volume is refused.

A volume is numeric when it is a finite decimal (optional leading sign).
Blank volume is unchanged. A numeric volume must be written as a plain
number with no leading plus. A well cell that began with a formula prefix
must still carry the rest of that text, and the cell the CSV parser returns
must not itself start with a formula prefix.
"""
from __future__ import annotations

import csv
import io
import math
import re
from typing import Iterable, Optional
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash
from models.flexible_experiment import DataParser, ParserAnalysis, RobotWorklistConfig
from models.instrument import Instrument
from models.user import Permission, Role, User, role_permissions

LIQUID_HANDLER_TYPE_ID = "a1000001-0002-4001-8001-000000000004"
FORMULA_PREFIXES = "=+-@\t\r"
_PLAIN_NUMBER = re.compile(
    r"^-?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$"
)
_NUMERIC_TEXT = re.compile(
    r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?$"
)

# Distinct imported strings. The characters before the marker are formula
# prefixes Excel treats as the start of a formula.
WELL_FORMULAS = (
    "=cmd|'/c calc'!A0",
    "+CMD_MARKER_BETA",
    "-CMD_MARKER_GAMMA",
    "@CMD_MARKER_DELTA",
    "\t=CMD_MARKER_TAB",
    "\r@CMD_MARKER_CR",
    '=1+1,"marked"',
)


def _template_definition() -> dict:
    return {
        "experiment_name": "Liquid handler transfer",
        "description": "Worklist import",
        "protocol_steps": ["transfer"],
        "transfer_steps": [],
        "result_columns": [],
        "acceptance_criteria": None,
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
                            "instrument_type_id": LIQUID_HANDLER_TYPE_ID,
                            "required": True,
                            "run_import": True,
                        }
                    ]
                },
            }
        ],
    }


def _grant(session: Session, role: Role, perm: Permission) -> None:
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


def _user(session: Session, org_id, role_name: str, username: str) -> User:
    role = session.query(Role).filter(Role.name == role_name).one_or_none()
    if role is None:
        role = Role(name=role_name, description=role_name)
        session.add(role)
        session.flush()
    perm = session.query(Permission).filter(Permission.name == "experiment:manage").one_or_none()
    if perm is None:
        perm = Permission(name="experiment:manage", description="Manage experiments")
        session.add(perm)
        session.flush()
    _grant(session, role, perm)
    user = User(
        name=f"{username}-{uuid4().hex[:8]}",
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash("placeholder"),
        role_id=role.id,
        client_id=org_id,
        must_change_password=False,
    )
    session.add(user)
    session.flush()
    return user


def _headers(user: User, role_name: str) -> dict:
    token = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": ["experiment:manage"],
        }
    )
    return {"Authorization": f"Bearer {token}"}


def _csv_bytes(rows: list[list[str]]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")


def _parser_config(volume_type: str) -> dict:
    return {
        "schema_version": "1",
        "delimiter": ",",
        "encoding": "utf-8",
        "skip_rows": 0,
        "header_row": 0,
        "columns": [
            {"source_col": "Source", "field_name": "src", "data_type": "string"},
            {"source_col": "Dest", "field_name": "dst", "data_type": "string"},
            {"source_col": "Vol", "field_name": "vol", "data_type": volume_type},
        ],
        "well_col": None,
        "sample_col": None,
    }


def _worklist_config(explicit_columns: bool) -> dict:
    step = {"step": 1, "mandatory_review": False}
    if explicit_columns:
        step.update(
            {
                "source_well_col": "src",
                "dest_well_col": "dst",
                "volume_col": "vol",
            }
        )
    return {"steps": [step]}


def _attach_parser(
    db_session: Session,
    *,
    template_id: str,
    analysis_id: str,
    instrument_id: str,
    volume_type: str,
    explicit_columns: bool,
    active: bool = True,
    is_default: bool = True,
) -> DataParser:
    parser = DataParser(
        name=f"Worklist parser {uuid4().hex[:8]}",
        parser_config=_parser_config(volume_type),
        instrument_id=instrument_id,
        version_group_id=uuid4(),
        version=1,
        active=active,
    )
    db_session.add(parser)
    db_session.flush()
    db_session.add(
        ParserAnalysis(
            parser_id=parser.id,
            analysis_id=analysis_id,
            is_default=is_default,
        )
    )
    db_session.add(
        RobotWorklistConfig(
            experiment_template_id=template_id,
            name="Robot worklist",
            worklist_config=_worklist_config(explicit_columns),
        )
    )
    db_session.flush()
    return parser


@pytest.fixture
def worklist_world(client: TestClient, db_session: Session, system_org, run_analysis_id, cohort_sample_id):
    """A running liquid-handler run whose parser stores well text as strings.

    Importer and colleague are lab employees on the system client, the seat
    that can open a sample it did not create and import onto a run.
    """
    importer = _user(db_session, system_org.id, "Lab Technician", f"tech-{uuid4().hex[:8]}")
    colleague = _user(db_session, system_org.id, "Lab Manager", f"mgr-{uuid4().hex[:8]}")
    importer_headers = _headers(importer, "Lab Technician")
    colleague_headers = _headers(colleague, "Lab Manager")

    template = client.post(
        "/v1/experiment-templates",
        json={
            "name": f"WL {uuid4().hex[:8]}",
            "description": "worklist formula spec",
            "template_definition": _template_definition(),
        },
        headers=importer_headers,
    )
    assert template.status_code == 201, template.text
    template_id = template.json()["id"]

    instrument = Instrument(
        name=f"LH-{uuid4().hex[:8]}",
        instrument_type_id=LIQUID_HANDLER_TYPE_ID,
        status="in_service",
        active=True,
        maintenance_tracked=False,
    )
    db_session.add(instrument)
    db_session.flush()

    parser = _attach_parser(
        db_session,
        template_id=template_id,
        analysis_id=run_analysis_id,
        instrument_id=str(instrument.id),
        volume_type="string",
        explicit_columns=True,
    )

    created = client.post(
        "/v1/lims-runs",
        json={
            "name": f"Run {uuid4().hex[:8]}",
            "experiment_template_id": template_id,
            "analysis_id": run_analysis_id,
        },
        headers=importer_headers,
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    started = client.patch(
        f"/v1/lims-runs/{run_id}/start",
        json={"sample_ids": [cohort_sample_id]},
        headers=importer_headers,
    )
    assert started.status_code == 200, started.text

    return {
        "client": client,
        "db_session": db_session,
        "importer_headers": importer_headers,
        "colleague_headers": colleague_headers,
        "run_id": run_id,
        "instrument_id": str(instrument.id),
        "parser_id": str(parser.id),
        "template_id": template_id,
        "analysis_id": run_analysis_id,
    }


def _import_csv(world: dict, rows: list[list[str]], parser_id: Optional[str] = None):
    data = {"instrument_id": world["instrument_id"]}
    if parser_id:
        data["parser_id"] = parser_id
    return world["client"].post(
        f"/v1/lims-runs/{world['run_id']}/import-file",
        files={"file": ("transfer.csv", _csv_bytes(rows), "text/csv")},
        data=data,
        headers=world["importer_headers"],
    )


def _import_json(world: dict, rows: list[dict], parser_id: Optional[str] = None):
    payload = {
        "rows": rows,
        "instrument_id": world["instrument_id"],
        "parser_id": parser_id or world["parser_id"],
    }
    return world["client"].post(
        f"/v1/lims-runs/{world['run_id']}/import",
        json=payload,
        headers=world["importer_headers"],
    )


def _download(world: dict, headers: Optional[dict] = None):
    return world["client"].get(
        f"/v1/lims-runs/{world['run_id']}/worklist",
        headers=headers or world["colleague_headers"],
    )


def _parsed_worklist(response) -> list[list[str]]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers.get("content-disposition", "")
    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows, response.text
    assert rows[0] == ["source_well", "dest_well", "volume"]
    return rows[1:]


def _is_plain_number(cell: str) -> bool:
    if not _PLAIN_NUMBER.fullmatch(cell):
        return False
    try:
        value = float(cell)
    except ValueError:
        return False
    return math.isfinite(value)


def _formula_active(cell: str) -> bool:
    if cell == "" or _is_plain_number(cell):
        return False
    return cell[0] in FORMULA_PREFIXES


def _body(raw: str) -> str:
    index = 0
    while index < len(raw) and raw[index] in FORMULA_PREFIXES:
        index += 1
    body = raw[index:]
    assert body, raw
    return body


def _assert_safe_sheet(rows: list[list[str]], raw_formulas: Iterable[str]) -> None:
    flat = [cell for row in rows for cell in row]
    for cell in flat:
        assert not _formula_active(cell), f"formula-active worklist cell: {cell!r}"
    for raw in raw_formulas:
        assert any(_body(raw) in cell for cell in flat), (
            f"neutralized cell dropped the imported text {raw!r}; sheet={rows!r}"
        )


def _assert_volume(cell: str, expected) -> None:
    if expected is None or expected == "":
        assert cell == ""
        return
    assert _is_plain_number(cell), f"volume is not a plain number: {cell!r}"
    assert float(cell) == float(expected)


def _assert_volume_refused(imported, downloaded, raw_volume: str) -> None:
    """Non-numeric volume must not be published as a worklist CSV.

    Refusing the import is enough when the row is not stored. Refusing the
    download is enough when the row was stored. A download that still parses
    as the worklist and contains the raw volume fails either way.
    """
    if imported.status_code == 200:
        assert downloaded.status_code == 400, downloaded.text
        disposition = downloaded.headers.get("content-disposition", "")
        assert "attachment" not in disposition
        assert not downloaded.headers.get("content-type", "").startswith("text/csv")
        assert not downloaded.text.lstrip().startswith("source_well,dest_well,volume")
        return
    assert imported.status_code == 422, imported.text
    if downloaded.headers.get("content-type", "").startswith("text/csv"):
        sheet = _parsed_worklist(downloaded)
        assert all(raw_volume not in cell for row in sheet for cell in row)
    else:
        assert downloaded.status_code == 400, downloaded.text
        assert not downloaded.text.lstrip().startswith("source_well,dest_well,volume")


def test_csv_import_formula_prefixes_are_neutralized_for_colleague(worklist_world):
    """File import of string columns mapped to the three worklist fields."""
    rows = [
        ["Source", "Dest", "Vol"],
        ["A01", "H12", "10"],
        ["B02", "C03", "0"],
        ["D04", "E05", "-2.5"],
        ["F06", "G07", "+10"],
        ["P01", "P02", ""],
        [WELL_FORMULAS[0], "B01", "1"],
        ["A02", WELL_FORMULAS[1], "1"],
        [WELL_FORMULAS[2], WELL_FORMULAS[3], "1.5"],
        [WELL_FORMULAS[6], "B09", "3"],
    ]
    imported = _import_csv(worklist_world, rows)
    assert imported.status_code == 200, imported.text

    sheet = _parsed_worklist(_download(worklist_world))
    benign = {
        ("A01", "H12"): "10",
        ("B02", "C03"): "0",
        ("D04", "E05"): "-2.5",
        ("F06", "G07"): "+10",
        ("P01", "P02"): "",
    }
    _assert_safe_sheet(
        sheet,
        [WELL_FORMULAS[0], WELL_FORMULAS[1], WELL_FORMULAS[2], WELL_FORMULAS[3], WELL_FORMULAS[6]],
    )
    for (source, dest), volume in benign.items():
        match = [row for row in sheet if row[0] == source and row[1] == dest]
        assert len(match) == 1, sheet
        _assert_volume(match[0][2], volume)


def test_default_worklist_column_names_are_neutralized(
    client, db_session, system_org, run_analysis_id, cohort_sample_id
):
    """Omitted source/dest/volume column names fall back to those field names."""
    world = _running_run(
        client,
        db_session,
        system_org,
        run_analysis_id,
        cohort_sample_id,
        explicit_columns=False,
        field_names=("source_well", "dest_well", "volume"),
        headers=("SourceWell", "DestWell", "Volume"),
    )
    imported = _import_csv(
        world,
        [
            ["SourceWell", "DestWell", "Volume"],
            ["A01", "H12", "10"],
            ["=CMD_MARKER_DEFAULT", "B01", "4"],
        ],
    )
    assert imported.status_code == 200, imported.text
    sheet = _parsed_worklist(_download(world))
    match = [row for row in sheet if row[0] == "A01" and row[1] == "H12"]
    assert len(match) == 1, sheet
    _assert_volume(match[0][2], "10")
    _assert_safe_sheet(sheet, ["=CMD_MARKER_DEFAULT"])


def test_json_import_keeps_whitespace_prefixes_out_of_the_worklist(worklist_world):
    """JSON import does not run parser coercion, including leading tab and CR."""
    imported = _import_json(
        worklist_world,
        [
            {"row_data": {"src": "A01", "dst": "H12", "vol": 10}},
            {
                "row_data": {
                    "src": WELL_FORMULAS[4],
                    "dst": WELL_FORMULAS[5],
                    "vol": "+10",
                }
            },
        ],
    )
    assert imported.status_code == 200, imported.text
    sheet = _parsed_worklist(_download(worklist_world))
    match = [row for row in sheet if row[0] == "A01" and row[1] == "H12"]
    assert len(match) == 1, sheet
    _assert_volume(match[0][2], 10)
    plus = [row for row in sheet if _is_plain_number(row[2]) and float(row[2]) == 10 and row[0] != "A01"]
    assert plus, sheet
    _assert_safe_sheet(sheet, [WELL_FORMULAS[4], WELL_FORMULAS[5]])


@pytest.mark.parametrize(
    "raw_volume",
    ["=1+1", "10uL", "+2+3", "@SUM(1+1)", " -1+2", "inf", "nan"],
)
def test_csv_non_numeric_volume_is_not_published(worklist_world, raw_volume):
    imported = _import_csv(
        worklist_world,
        [
            ["Source", "Dest", "Vol"],
            ["A01", "H12", "10"],
            ["B01", "C01", raw_volume],
        ],
    )
    downloaded = _download(worklist_world)
    _assert_volume_refused(imported, downloaded, raw_volume)


def test_json_import_non_numeric_volume_bypasses_float_parser(worklist_world):
    """A float column still accepts a formula string on the JSON import route."""
    float_parser = _attach_parser(
        worklist_world["db_session"],
        template_id=worklist_world["template_id"],
        analysis_id=worklist_world["analysis_id"],
        instrument_id=worklist_world["instrument_id"],
        volume_type="float",
        explicit_columns=True,
        is_default=False,
    )
    # The request parses ids as UUIDs. Expire so the stored instrument id
    # reloads as a UUID and matches that parser.
    worklist_world["db_session"].expire_all()
    raw_volume = "=cmd|'/c calc'!A0"
    imported = _import_json(
        worklist_world,
        [
            {
                "row_data": {
                    "src": "A01",
                    "dst": "H12",
                    "vol": raw_volume,
                }
            }
        ],
        parser_id=str(float_parser.id),
    )
    downloaded = _download(worklist_world)
    _assert_volume_refused(imported, downloaded, raw_volume)


@pytest.mark.parametrize("volume_type", ["float", "integer"])
def test_numeric_csv_column_does_not_persist_a_formula(
    client, db_session, system_org, run_analysis_id, cohort_sample_id, volume_type
):
    """Typed numeric cells fail the parse and must not be stored first."""
    world = _running_run(
        client,
        db_session,
        system_org,
        run_analysis_id,
        cohort_sample_id,
        explicit_columns=True,
        volume_type=volume_type,
        field_names=("src", "dst", "vol"),
        headers=("Source", "Dest", "Vol"),
    )
    raw_volume = "=1+1" if volume_type == "float" else "=2+2"
    imported = _import_csv(
        world,
        [["Source", "Dest", "Vol"], ["A01", "H12", raw_volume]],
    )
    assert imported.status_code == 422, imported.text
    downloaded = _download(world)
    sheet = _parsed_worklist(downloaded)
    assert sheet == []
    assert raw_volume not in downloaded.text


def _running_run(
    client,
    db_session,
    system_org,
    run_analysis_id,
    cohort_sample_id,
    *,
    explicit_columns: bool,
    field_names: tuple[str, str, str],
    headers: tuple[str, str, str],
    volume_type: str = "string",
):
    """Same product setup as worklist_world, with the parser field names swapped.

    ``headers`` are the file columns. ``field_names`` are the stored keys the
    worklist step reads. The default worklist names are used when
    ``explicit_columns`` is false, so ``field_names`` must be source_well,
    dest_well, and volume in that case.
    """
    importer = _user(db_session, system_org.id, "Lab Technician", f"tech-{uuid4().hex[:8]}")
    colleague = _user(db_session, system_org.id, "Lab Manager", f"mgr-{uuid4().hex[:8]}")
    importer_headers = _headers(importer, "Lab Technician")
    colleague_headers = _headers(colleague, "Lab Manager")
    template = client.post(
        "/v1/experiment-templates",
        json={
            "name": f"WL {uuid4().hex[:8]}",
            "template_definition": _template_definition(),
        },
        headers=importer_headers,
    )
    assert template.status_code == 201, template.text
    template_id = template.json()["id"]
    instrument = Instrument(
        name=f"LH-{uuid4().hex[:8]}",
        instrument_type_id=LIQUID_HANDLER_TYPE_ID,
        status="in_service",
        active=True,
        maintenance_tracked=False,
    )
    db_session.add(instrument)
    db_session.flush()
    source_col, dest_col, vol_col = headers
    src_field, dst_field, vol_field = field_names
    parser = DataParser(
        name=f"Worklist parser {uuid4().hex[:8]}",
        parser_config={
            "schema_version": "1",
            "delimiter": ",",
            "encoding": "utf-8",
            "skip_rows": 0,
            "header_row": 0,
            "columns": [
                {"source_col": source_col, "field_name": src_field, "data_type": "string"},
                {"source_col": dest_col, "field_name": dst_field, "data_type": "string"},
                {"source_col": vol_col, "field_name": vol_field, "data_type": volume_type},
            ],
            "well_col": None,
            "sample_col": None,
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
            name="Robot worklist",
            worklist_config=_worklist_config(explicit_columns),
        )
    )
    db_session.flush()
    created = client.post(
        "/v1/lims-runs",
        json={
            "name": f"Run {uuid4().hex[:8]}",
            "experiment_template_id": template_id,
            "analysis_id": run_analysis_id,
        },
        headers=importer_headers,
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    started = client.patch(
        f"/v1/lims-runs/{run_id}/start",
        json={"sample_ids": [cohort_sample_id]},
        headers=importer_headers,
    )
    assert started.status_code == 200, started.text
    return {
        "client": client,
        "db_session": db_session,
        "importer_headers": importer_headers,
        "colleague_headers": colleague_headers,
        "run_id": run_id,
        "instrument_id": str(instrument.id),
        "parser_id": str(parser.id),
        "template_id": template_id,
        "analysis_id": run_analysis_id,
    }
