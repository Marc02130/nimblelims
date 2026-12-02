"""Calculations S10: a calculation reads values already in the same LIMS run.

The run is the Test's ``lims_run_id``. A different id in ``X-Lims-Run-Id``
stops ``reference_missing`` and returns no id and no value. Two matches are
``reference_ambiguous``. ``lims_run_data.row_data`` is one top-level key.
OQ-CALC-40 and OQ-CALC-41 are not decided here.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.main import app
from app.services.calculation_attempt_service import calculation_r_client
from models.entry import Entry, EntryFieldDefinition, EntryFieldValue
from models.experiment import Experiment, ExperimentDetail
from models.field_definition import FieldDefinition
from models.sample import Sample
from tests.test_calculation_attempts_s9_api import (  # noqa: F401
    StubClient,
    _activated,
    _calculate,
    _cfg,
    _copy_raw,
    _run_with_raw,
)


@pytest.fixture
def r_stub():
    stub = StubClient()
    app.dependency_overrides[calculation_r_client] = lambda: stub
    yield stub
    app.dependency_overrides.pop(calculation_r_client, None)
from tests.test_calculation_result_entry_s6 import _started_run
from tests.test_result_promotion import (
    analysis_and_analyte,
    auth_headers,
    sample_id,
    template_id,
)


def _binding(entry_type: str, field_name: str, match: Optional[dict] = None) -> dict:
    body = {"kind": "run_field", "entry_type": entry_type, "field_name": field_name}
    if match is not None:
        body["match"] = match
    return body


def _copy_of(binding: dict) -> dict:
    stage = {**_copy_raw(), "bindings": {"value": binding}}
    return _cfg(stage, result={"stage": "copy", "output": "calculated"}, name="Read")


def _field(db, user, name: str) -> FieldDefinition:
    field = FieldDefinition(
        name=name,
        entity_type="experiment",
        data_type="text",
        display_name=name,
        is_materialized_column=False,
        created_by=user.id,
        modified_by=user.id,
    )
    db.add(field)
    db.flush()
    return field


def _entry(db, user, run_id, entry_type: str) -> Entry:
    entry = Entry(
        lims_run_id=None if run_id is None else UUID(str(run_id)),
        entry_type=entry_type,
        name=f"S10 {uuid4().hex[:8]}",
        created_by=user.id,
        modified_by=user.id,
    )
    db.add(entry)
    db.flush()
    return entry


def _cell(db, user, entry, field, sample, value: Optional[str]) -> EntryFieldValue:
    db.add(EntryFieldDefinition(entry_id=entry.id, field_definition_id=field.id, sort_order=0))
    cell = EntryFieldValue(
        entry_id=entry.id,
        field_definition_id=field.id,
        sample_id=None if sample is None else UUID(str(sample)),
        value_text=value,
        created_by=user.id,
    )
    db.add(cell)
    db.commit()
    return cell


def _started(client, headers, ids, template, sample):
    return _run_with_raw(client, headers, ids, template, sample, {"lead_id": "1"})


def _insert_row_data(db, user, run_id, sample_id, payload: str, well: str = "A1"):
    row_id = uuid4()
    db.execute(
        text(
            """
            INSERT INTO lims_run_data (id, lims_run_id, sample_id, well_position, row_data, created_by)
            VALUES (:id, :run, :sample, :well, CAST(:payload AS jsonb), :user)
            """
        ),
        {
            "id": row_id,
            "run": UUID(run_id),
            "sample": None if sample_id is None else UUID(str(sample_id)),
            "well": well,
            "payload": payload,
            "user": user.id,
        },
    )
    db.commit()
    return row_id


def test_an_entry_field_on_the_same_run_is_read_and_not_written(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    name = f"OD-{uuid4().hex[:8]}"
    _activated(client, auth_headers, ids, _copy_of(_binding("experiment_sample_data", name)))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    field = _field(db_session, test_admin_user, name)
    entry = _entry(db_session, test_admin_user, run_id, "experiment_sample_data")
    cell = _cell(db_session, test_admin_user, entry, field, sample_id, "0.050")
    before = db_session.execute(
        text("SELECT value_text, modified_at FROM entry_field_values WHERE id = :id"),
        {"id": cell.id},
    ).one()
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["result_entry"]["calculated_result"] == "0.050"
    assert body["result_entry"]["reported_result"] == "0.050"
    source = body["attempt"]["inputs_read"][0]
    assert source["record_id"] == str(cell.id)
    assert source["field"] == name
    assert source["value"] == "0.050"
    assert source["lims_run_id"] == run_id
    after = db_session.execute(
        text("SELECT value_text, modified_at FROM entry_field_values WHERE id = :id"),
        {"id": cell.id},
    ).one()
    assert after == before
    assert r_stub.health_reads == 0


def test_a_second_matching_entry_is_reference_ambiguous(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    name = f"OD-{uuid4().hex[:8]}"
    _activated(client, auth_headers, ids, _copy_of(_binding("experiment_sample_data", name)))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    field = _field(db_session, test_admin_user, name)
    first = _entry(db_session, test_admin_user, run_id, "experiment_sample_data")
    _cell(db_session, test_admin_user, first, field, sample_id, "0.050")
    second = _entry(db_session, test_admin_user, run_id, "experiment_sample_data")
    _cell(db_session, test_admin_user, second, field, sample_id, "0.060")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    attempt = r.json()["attempt"]
    assert attempt["stop_code"] == "reference_ambiguous"
    assert attempt["summary_code"] == "reference_ambiguous"
    assert "run_failed" not in (attempt["stop_code"], attempt["summary_code"])
    assert "2 values" in attempt["stop_detail"]
    assert name in attempt["stop_detail"]
    assert r.json()["result_entry"]["calculated_result"] is None
    assert attempt["inputs_read"] == []


def test_an_entry_on_another_run_or_only_an_experiment_is_reference_missing(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    name = f"OD-{uuid4().hex[:8]}"
    _activated(client, auth_headers, ids, _copy_of(_binding("experiment_sample_data", name)))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    other = _started_run(client, auth_headers, ids, template_id, sample_id)
    field = _field(db_session, test_admin_user, name)
    other_entry = _entry(db_session, test_admin_user, other, "experiment_sample_data")
    cell = _cell(db_session, test_admin_user, other_entry, field, sample_id, "0.050")
    experiment = Experiment(
        name=f"S10 {uuid4().hex[:8]}",
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add(experiment)
    db_session.flush()
    only_experiment = Entry(
        experiment_id=experiment.id,
        entry_type="experiment_sample_data",
        name=f"Experiment only {uuid4().hex[:6]}",
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add(only_experiment)
    db_session.flush()
    db_session.add(
        EntryFieldValue(
            entry_id=only_experiment.id,
            field_definition_id=field.id,
            sample_id=UUID(sample_id),
            value_text="8.888",
            created_by=test_admin_user.id,
        )
    )
    db_session.add(
        ExperimentDetail(
            experiment_id=experiment.id,
            detail_type="note",
            content={name: "9.999"},
            created_by=test_admin_user.id,
        )
    )
    db_session.commit()
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_missing"
    assert r.json()["result_entry"]["calculated_result"] is None
    assert str(cell.id) not in r.text
    assert "8.888" not in r.text
    assert "9.999" not in r.text
    assert "0.050" not in r.text


def test_a_supplied_run_id_that_is_not_the_tests_run_returns_no_id_and_no_value(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": "0.050"}')
    wrong = client.post(
        f"/v1/lims-runs/{run_id}/result-entries/{rows['lead_id']['id']}/calculate",
        headers={**auth_headers, "X-Lims-Run-Id": str(uuid4())},
    )
    assert wrong.status_code == 200, wrong.text
    attempt = wrong.json()["attempt"]
    assert attempt["stop_code"] == "reference_missing"
    assert attempt["inputs_read"] == []
    assert "different LIMS run" in attempt["stop_detail"]
    assert wrong.json()["result_entry"]["calculated_result"] is None
    assert "0.050" not in wrong.text

    same = client.post(
        f"/v1/lims-runs/{run_id}/result-entries/{rows['lead_id']['id']}/calculate",
        headers={**auth_headers, "X-Lims-Run-Id": run_id},
    )
    assert same.status_code == 400
    assert same.json()["detail"]["code"] == "already_calculated"


def test_a_header_that_names_the_tests_run_still_reads_the_value(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": "0.050"}')
    r = client.post(
        f"/v1/lims-runs/{run_id}/result-entries/{rows['lead_id']['id']}/calculate",
        headers={**auth_headers, "X-Lims-Run-Id": run_id},
    )
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.050"


def test_row_data_keeps_a_decimal_string_and_does_not_read_a_nested_key(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    row_id = _insert_row_data(
        db_session, test_admin_user, run_id, sample_id, '{"od": "0.050", "nested": {"raw": "7.777"}}'
    )
    before = db_session.execute(
        text("SELECT row_data::text, modified_at FROM lims_run_data WHERE id = :id"), {"id": row_id}
    ).one()
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["result_entry"]["calculated_result"] == "0.050"
    assert r.json()["attempt"]["inputs_read"][0]["record_id"] == str(row_id)
    after = db_session.execute(
        text("SELECT row_data::text, modified_at FROM lims_run_data WHERE id = :id"), {"id": row_id}
    ).one()
    assert after == before
    assert "7.777" not in r.text


def test_a_json_number_is_the_stored_decimal_text(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": 1.25}')
    stored = db_session.execute(
        text("SELECT row_data ->> 'od' FROM lims_run_data WHERE lims_run_id = :run"),
        {"run": UUID(run_id)},
    ).scalar_one()
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["result_entry"]["calculated_result"] == stored == "1.25"


def test_a_row_data_value_that_is_not_a_decimal_is_reference_missing_and_not_zero(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    payloads = ['{"od": "N/A"}', '{"od": ""}', '{"od": null}', '{"od": true}', '{"od": {}}', '{"od": []}']
    for payload in payloads:
        run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
        _insert_row_data(db_session, test_admin_user, run_id, sample_id, payload)
        r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
        assert r.json()["attempt"]["stop_code"] == "reference_missing", payload
        assert r.json()["result_entry"]["calculated_result"] is None
        assert r.json()["result_entry"]["reported_result"] is None
        assert r.json()["attempt"]["inputs_read"] == []


def test_a_dotted_path_into_row_data_is_not_read(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od.raw")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": {"raw": "0.050"}}')
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_missing"
    assert "dotted path" in r.json()["attempt"]["stop_detail"]
    assert "0.050" not in r.text


def test_two_rows_for_one_well_are_reference_ambiguous(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": "0.050"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": "0.060"}', well="A1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_ambiguous"
    assert "2 values" in r.json()["attempt"]["stop_detail"]
    assert r.json()["result_entry"]["calculated_result"] is None


def test_a_row_without_the_samples_project_is_not_read(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, None, '{"od": "9.001"}')
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": "0.050"}', well="B2")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["result_entry"]["calculated_result"] == "0.050"
    assert "9.001" not in r.text


def test_a_json_number_keeps_a_trailing_zero(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    """A JSON number is the stored token text. Postgres jsonb keeps 0.050 as 0.050."""
    ids = analysis_and_analyte
    _activated(client, auth_headers, ids, _copy_of(_binding("lims_run_data", "od")))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    _insert_row_data(db_session, test_admin_user, run_id, sample_id, '{"od": 0.050}')
    stored = db_session.execute(
        text("SELECT row_data ->> 'od' FROM lims_run_data WHERE lims_run_id = :run"),
        {"run": UUID(run_id)},
    ).scalar_one()
    assert stored == "0.050"
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["result_entry"]["calculated_result"] == "0.050"


def test_experiment_data_on_the_samples_row_is_read(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    name = f"OD-{uuid4().hex[:8]}"
    _activated(client, auth_headers, ids, _copy_of(_binding("experiment_data", name)))
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    field = _field(db_session, test_admin_user, name)
    entry = _entry(db_session, test_admin_user, run_id, "experiment_data")
    _cell(db_session, test_admin_user, entry, field, sample_id, "0.050")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.050"


def _qc_sample(db, user, like_id, name: str, code: str, parent_id=None):
    """Another sample in the same project, with a QC type code."""
    from models.list import List, ListEntry

    original = db.get(Sample, UUID(like_id))
    qc_list = List(
        name=f"qc-{uuid4().hex[:8]}",
        description="QC types",
        created_by=user.id,
        modified_by=user.id,
    )
    db.add(qc_list)
    db.flush()
    qc = ListEntry(
        name=f"{code}-{uuid4().hex[:6]}",
        list_id=qc_list.id,
        code=code,
        created_by=user.id,
        modified_by=user.id,
    )
    db.add(qc)
    db.flush()
    sample = Sample(
        name=name,
        sample_type=original.sample_type,
        status=original.status,
        matrix=original.matrix,
        project_id=original.project_id,
        qc_type=qc.id,
        parent_sample_id=parent_id,
        created_by=user.id,
        modified_by=user.id,
    )
    db.add(sample)
    db.commit()
    return sample


def test_a_qc_type_match_reads_the_spike_and_not_the_sample_being_calculated(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    name = f"OD-{uuid4().hex[:8]}"
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("experiment_sample_data", name, match={"qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    spike = _qc_sample(db_session, test_admin_user, sample_id, f"Spike {uuid4().hex[:6]}", "spike")
    field = _field(db_session, test_admin_user, name)
    own = _entry(db_session, test_admin_user, run_id, "experiment_sample_data")
    _cell(db_session, test_admin_user, own, field, sample_id, "0.010")
    spiked = _entry(db_session, test_admin_user, run_id, "experiment_sample_data")
    _cell(db_session, test_admin_user, spiked, field, spike.id, "0.080")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.080"
    assert "0.010" not in r.text


def test_a_sample_name_match_reads_that_sample_and_not_a_spike(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"sample_name": True})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    spike = _qc_sample(db_session, test_admin_user, sample_id, f"Spike {uuid4().hex[:6]}", "spike")
    _insert_row_data(db_session, test_admin_user, run_id, UUID(sample_id), '{"od": "0.040"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, spike.id, '{"od": "0.090"}', well="B1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.040"


def test_sample_name_and_qc_type_together_exclude_a_different_spike(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    name = f"OD-{uuid4().hex[:8]}"
    subject = db_session.get(Sample, UUID(sample_id))
    subject.qc_type = None
    db_session.commit()
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"sample_name": True, "qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    other = _qc_sample(db_session, test_admin_user, sample_id, f"Other {uuid4().hex[:6]}", "spike")
    _insert_row_data(db_session, test_admin_user, run_id, other.id, '{"od": "0.090"}')
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_missing"
    assert "0.090" not in r.text


def test_a_child_with_qc_type_spike_is_read_and_not_the_sample_or_an_unrelated_spike(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"parent": "child", "qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    child = _qc_sample(
        db_session, test_admin_user, sample_id, f"Child {uuid4().hex[:6]}", "spike", parent_id=UUID(sample_id)
    )
    grandchild = _qc_sample(
        db_session, test_admin_user, sample_id, f"Grand {uuid4().hex[:6]}", "spike", parent_id=child.id
    )
    other = _qc_sample(db_session, test_admin_user, sample_id, f"Other {uuid4().hex[:6]}", "spike")
    _insert_row_data(db_session, test_admin_user, run_id, UUID(sample_id), '{"od": "0.010"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, child.id, '{"od": "0.080"}', well="B1")
    _insert_row_data(db_session, test_admin_user, run_id, grandchild.id, '{"od": "0.099"}', well="C1")
    _insert_row_data(db_session, test_admin_user, run_id, other.id, '{"od": "0.070"}', well="D1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.080"
    assert "0.010" not in r.text and "0.099" not in r.text and "0.070" not in r.text


def test_a_child_duplicate_is_read_and_a_spike_child_is_not(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"parent": "child", "qc_type": "duplicate"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    duplicate = _qc_sample(
        db_session, test_admin_user, sample_id, f"Dup {uuid4().hex[:6]}", "duplicate", parent_id=UUID(sample_id)
    )
    spike = _qc_sample(
        db_session, test_admin_user, sample_id, f"Spike {uuid4().hex[:6]}", "spike", parent_id=UUID(sample_id)
    )
    _insert_row_data(db_session, test_admin_user, run_id, duplicate.id, '{"od": "0.080"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, spike.id, '{"od": "0.070"}', well="B1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.080"
    assert "0.070" not in r.text


def test_a_sibling_duplicate_is_read_when_the_match_names_duplicate(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    parent = _qc_sample(db_session, test_admin_user, sample_id, f"Parent {uuid4().hex[:6]}", "negative")
    subject = db_session.get(Sample, UUID(sample_id))
    subject.parent_sample_id = parent.id
    db_session.commit()
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"parent": "same_parent", "qc_type": "duplicate"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    duplicate = _qc_sample(
        db_session, test_admin_user, sample_id, f"Dup {uuid4().hex[:6]}", "duplicate", parent_id=parent.id
    )
    spike = _qc_sample(
        db_session, test_admin_user, sample_id, f"Spike {uuid4().hex[:6]}", "spike", parent_id=parent.id
    )
    _insert_row_data(db_session, test_admin_user, run_id, duplicate.id, '{"od": "0.060"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, spike.id, '{"od": "0.050"}', well="B1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.060"
    assert "0.050" not in r.text


def test_two_children_with_the_same_qc_type_are_reference_ambiguous(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"parent": "child", "qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    first = _qc_sample(
        db_session, test_admin_user, sample_id, f"Child A {uuid4().hex[:6]}", "spike", parent_id=UUID(sample_id)
    )
    second = _qc_sample(
        db_session, test_admin_user, sample_id, f"Child B {uuid4().hex[:6]}", "spike", parent_id=UUID(sample_id)
    )
    _insert_row_data(db_session, test_admin_user, run_id, first.id, '{"od": "0.050"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, second.id, '{"od": "0.060"}', well="B1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_ambiguous"
    assert "2 values" in r.json()["attempt"]["stop_detail"]
    assert r.json()["result_entry"]["calculated_result"] is None


def test_a_sibling_that_shares_the_parent_and_qc_type_is_read(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    parent = _qc_sample(db_session, test_admin_user, sample_id, f"Parent {uuid4().hex[:6]}", "negative")
    subject = db_session.get(Sample, UUID(sample_id))
    subject.parent_sample_id = parent.id
    db_session.commit()
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"parent": "same_parent", "qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    sibling = _qc_sample(
        db_session, test_admin_user, sample_id, f"Sib {uuid4().hex[:6]}", "spike", parent_id=parent.id
    )
    child = _qc_sample(
        db_session, test_admin_user, sample_id, f"Kid {uuid4().hex[:6]}", "spike", parent_id=UUID(sample_id)
    )
    _insert_row_data(db_session, test_admin_user, run_id, UUID(sample_id), '{"od": "0.010"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, sibling.id, '{"od": "0.080"}', well="B1")
    _insert_row_data(db_session, test_admin_user, run_id, child.id, '{"od": "0.030"}', well="C1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.status_code == 200, r.text
    assert r.json()["result_entry"]["calculated_result"] == "0.080"
    assert "0.010" not in r.text and "0.030" not in r.text


def test_a_missing_parent_is_not_shared(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    subject = db_session.get(Sample, UUID(sample_id))
    subject.parent_sample_id = None
    db_session.commit()
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"parent": "same_parent", "qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    other = _qc_sample(db_session, test_admin_user, sample_id, f"Loose {uuid4().hex[:6]}", "spike")
    _insert_row_data(db_session, test_admin_user, run_id, UUID(sample_id), '{"od": "0.010"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, other.id, '{"od": "0.090"}', well="B1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_missing"
    assert "0.010" not in r.text and "0.090" not in r.text


def test_two_samples_with_the_same_qc_type_are_reference_ambiguous(
    client, auth_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub, test_admin_user
):
    ids = analysis_and_analyte
    _activated(
        client,
        auth_headers,
        ids,
        _copy_of(_binding("lims_run_data", "od", match={"qc_type": "spike"})),
    )
    run_id, rows = _started(client, auth_headers, ids, template_id, sample_id)
    first = _qc_sample(db_session, test_admin_user, sample_id, f"Spike A {uuid4().hex[:6]}", "spike")
    second = _qc_sample(db_session, test_admin_user, sample_id, f"Spike B {uuid4().hex[:6]}", "spike")
    _insert_row_data(db_session, test_admin_user, run_id, first.id, '{"od": "0.050"}', well="A1")
    _insert_row_data(db_session, test_admin_user, run_id, second.id, '{"od": "0.060"}', well="B1")
    r = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert r.json()["attempt"]["stop_code"] == "reference_ambiguous"
    assert "2 values" in r.json()["attempt"]["stop_detail"]
    assert r.json()["result_entry"]["calculated_result"] is None
