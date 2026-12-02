"""An Admin releases an analysis. Calculate refuses until that release.

Activate does not look at ``released_on``. A calculation of an unreleased
analysis is HTTP 400 and writes nothing (Marc, 2026-12-01).
"""
from __future__ import annotations

from uuid import UUID

import pytest

from sqlalchemy import text

from app.core.agent_context import agent_run_context
from app.main import app
from app.services.calculation_attempt_service import calculation_r_client
from models.analysis import Analysis
from tests.test_calculation_activation_s8_api import _activate, _issue
from tests.test_calculation_attempts_s9_api import (
    COPY_RAW_CFG,
    StubClient,
    _calculate,
    _counts,
    _put,
    _run_with_raw,
)
from tests.test_calculation_config_s7_api import manager_headers  # noqa: F401
from tests.test_result_promotion import (  # noqa: F401
    analysis_and_analyte,
    auth_headers,
    sample_id,
    template_id,
)


@pytest.fixture
def r_stub():
    stub = StubClient()
    app.dependency_overrides[calculation_r_client] = lambda: stub
    yield stub
    app.dependency_overrides.pop(calculation_r_client, None)


def _ready(client, headers, ids, template, sample):
    _put(client, headers, ids, COPY_RAW_CFG)
    token = _issue(client, headers, ids)
    assert _activate(client, headers, ids, token).status_code == 200
    return _run_with_raw(client, headers, ids, template, sample, {"lead_id": "0.026"})


def test_calculate_writes_nothing_until_an_admin_releases_the_analysis(
    client, auth_headers, manager_headers, analysis_and_analyte, sample_id, template_id, db_session, r_stub
):
    ids = analysis_and_analyte
    run_id, rows = _ready(client, auth_headers, ids, template_id, sample_id)
    before = _counts(db_session)
    refused = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"]["code"] == "analysis_not_released"
    assert "not released" in refused.json()["detail"]["message"]
    assert "Nothing was written" in refused.json()["detail"]["message"]
    assert _counts(db_session) == before
    row = db_session.get(Analysis, UUID(ids["analysis_id"]))
    assert row.released_on is None and row.released_by is None
    assert db_session.execute(
        text("SELECT calculated_result FROM result_entries WHERE id = :id"),
        {"id": UUID(rows["lead_id"]["id"])},
    ).scalar() is None

    denied = client.post(f"/v1/analyses/{ids['analysis_id']}/release", headers=manager_headers)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "admin_required"

    with agent_run_context():
        agent = client.post(f"/v1/analyses/{ids['analysis_id']}/release", headers=auth_headers)
    assert agent.status_code == 403
    assert agent.json()["detail"]["code"] == "agent_context_refused"

    version_before = row.version
    released = client.post(f"/v1/analyses/{ids['analysis_id']}/release", headers=auth_headers)
    assert released.status_code == 200, released.text
    body = released.json()
    db_session.expire_all()
    row = db_session.get(Analysis, UUID(ids["analysis_id"]))
    assert row.released_on is not None
    assert str(row.released_by) == body["released_by"] == str(row.released_by)
    assert row.version == version_before == body["version"]

    done = _calculate(client, auth_headers, run_id, rows["lead_id"]["id"])
    assert done.status_code == 200, done.text
    assert done.json()["result_entry"]["calculated_result"] == "0.026"
    assert done.json()["result_entry"]["reported_result"] == "0.026"


def test_a_release_request_does_not_accept_a_timestamp(
    client, auth_headers, analysis_and_analyte, db_session
):
    ids = analysis_and_analyte
    r = client.post(
        f"/v1/analyses/{ids['analysis_id']}/release",
        headers=auth_headers,
        json={"released_on": "2020-01-01T00:00:00Z"},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "unknown_field"
    row = db_session.get(Analysis, UUID(ids["analysis_id"]))
    assert row.released_on is None
