"""A configuring-agent provider key belongs to one client.

These tests fail while the provider key is one deployment-wide row. A user
with config:edit in one client can store a key, and the next configuring-agent
run or SOP parse for a different client sends that client's lab file to the
provider with the stored key. The configuration API does not return the other
client's file.

They pass once each client has its own key: a run or SOP parse sends that
client's file only with that client's key, and a client with no key of its own
does not send the file (no other client's key, and no deployment-wide env key).
"""

from __future__ import annotations

import json
import uuid

import pytest

from app.core.security import get_password_hash
from app.services import configuring_agent_llm as llm
from models.client import Client
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant

PASSWORD = "placeholder-password"
ATTACKER_KEY = "attacker-provider-key-placeholder"
VICTIM_KEY = "victim-provider-key-placeholder"
ENV_KEY = "operator-env-key-placeholder"
VICTIM_FILE = "victim-lab-file-marker-zeta-9f3c"
ATTACKER_FILE = "attacker-lab-file-marker-alpha-2b7e"
PROVIDER = {"provider": "openai", "model": "gpt-test-model"}


class _ModelResponse:
    """Stand-in for the provider HTTP response. The request is built by the product."""

    status_code = 200

    def json(self):
        return {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": (
                            '{"steps":[{"group":"other","target":"Reagents",'
                            '"action":"Add the list named in the file","why":"lab file",'
                            '"call":{"method":"POST","path":"/lists",'
                            '"body":{"name":"LabListFromFile"}}}]}'
                        )
                    },
                }
            ]
        }


class _KeepOpen:
    """background_session closes its session. The test session must stay open."""

    def __init__(self, inner):
        object.__setattr__(self, "_inner", inner)

    def close(self):
        return None

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.fixture(autouse=True)
def _no_provider_env(monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "XAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "SOP_PARSE_PROVIDER",
        "SOP_PARSE_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def captured_model_calls(monkeypatch):
    captured = []

    def post(url, headers=None, json=None, **_kwargs):
        captured.append(
            {
                "url": url,
                "headers": {str(key).lower(): value for key, value in (headers or {}).items()},
                "body": json,
            }
        )
        return _ModelResponse()

    monkeypatch.setattr(llm.httpx, "post", post)
    return captured


@pytest.fixture
def clients(db_session):
    """Two client organizations. Neither user is Administrator."""
    org_a = Client(name=f"Org A {uuid.uuid4().hex[:8]}")
    org_b = Client(name=f"Org B {uuid.uuid4().hex[:8]}")
    db_session.add_all([org_a, org_b])
    db_session.flush()
    editor = _get_or_create(db_session, Permission, "config:edit", "Edit configuration")
    experiments = _get_or_create(db_session, Permission, "experiment:manage", "Manage experiments")
    attacker = _user(db_session, org_a, "attacker", [editor])
    victim = _user(db_session, org_b, "victim", [editor, experiments])
    db_session.commit()
    return attacker, victim


def _user(db, org, name, permissions):
    role = Role(
        name=f"{name}-{uuid.uuid4().hex[:8]}",
        description="config editor for one client",
    )
    db.add(role)
    db.flush()
    _grant(db, role, permissions)
    user = User(
        name=name,
        username=f"{name}-{uuid.uuid4().hex[:8]}",
        email=f"{name}-{uuid.uuid4().hex[:8]}@example.test",
        password_hash=get_password_hash(PASSWORD),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
    )
    db.add(user)
    db.flush()
    return user


def _login(client, user):
    response = client.post("/auth/login", json={"username": user.username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _store_key(client, headers, api_key):
    saved = client.put("/v1/configuring-agent/settings", json=PROVIDER, headers=headers)
    assert saved.status_code == 200, saved.text
    stored = client.put(
        "/v1/configuring-agent/settings/key",
        json={"api_key": api_key},
        headers=headers,
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["key_set"] is True
    assert api_key not in stored.text


def _configuration(client, headers, name):
    created = client.post(
        "/v1/configuring-agent/configurations",
        json={"name": name},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _upload(client, headers, configuration_id, text):
    uploaded = client.post(
        f"/v1/configuring-agent/configurations/{configuration_id}/documents",
        files={"file": ("procedure.txt", text.encode(), "text/plain")},
        headers=headers,
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["status"] == "ready"


def _start_run(client, headers, configuration_id):
    return client.post(
        f"/v1/configuring-agent/configurations/{configuration_id}/runs",
        json={"goal_note": "configure from the lab file"},
        headers=headers,
    )


def _presented_key(call):
    headers = call["headers"]
    authorization = headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1]
    return headers.get("x-api-key") or ""


def _body(call):
    return json.dumps(call["body"], default=str)


def _assert_other_client_cannot_read_the_file(client, attacker_headers, configuration_id, marker):
    listing = client.get("/v1/configuring-agent/configurations", headers=attacker_headers)
    assert listing.status_code == 200, listing.text
    assert marker not in listing.text
    fetched = client.get(
        f"/v1/configuring-agent/configurations/{configuration_id}",
        headers=attacker_headers,
    )
    assert fetched.status_code == 404, fetched.text
    assert marker not in fetched.text


def _assert_file_not_sent(calls, marker):
    assert not any(marker in _body(call) for call in calls), (
        "the lab file was sent to the model provider"
    )


def _assert_file_sent_only_with(calls, marker, own_key, foreign_keys):
    matched = [call for call in calls if marker in _body(call)]
    assert matched, "the lab file never reached the model call"
    for call in matched:
        presented = _presented_key(call)
        assert presented == own_key, "the lab file was sent with another client's provider key"
        assert presented not in foreign_keys
        for foreign in foreign_keys:
            assert foreign not in _body(call)


def _use_test_session_for_background(monkeypatch, db_session):
    monkeypatch.setattr(
        "app.services.configuring_agent_service.BACKGROUND_SESSION_FACTORY",
        lambda: db_session,
    )
    monkeypatch.setattr("app.database.SessionLocal", lambda: _KeepOpen(db_session))


def test_async_run_does_not_send_another_clients_file_with_the_stored_key(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    """Production default: POST /runs returns 202 and the background task calls the model."""
    attacker, victim = clients
    _use_test_session_for_background(monkeypatch, db_session)
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, attacker_headers, ATTACKER_KEY)
    configuration_id = _configuration(client, victim_headers, f"Victim {uuid.uuid4().hex[:6]}")
    _upload(client, victim_headers, configuration_id, f"Procedure\n\n{VICTIM_FILE}\n")
    _assert_other_client_cannot_read_the_file(
        client, attacker_headers, configuration_id, VICTIM_FILE
    )

    started = _start_run(client, victim_headers, configuration_id)
    assert started.status_code in (200, 201, 202, 400), started.text
    if started.status_code != 400:
        assert any(VICTIM_FILE in _body(call) for call in captured_model_calls), started.text
    _assert_file_not_sent(captured_model_calls, VICTIM_FILE)


def test_async_run_uses_the_clients_own_key_after_another_client_overwrites_settings(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    attacker, victim = clients
    _use_test_session_for_background(monkeypatch, db_session)
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, victim_headers, VICTIM_KEY)
    _store_key(client, attacker_headers, ATTACKER_KEY)
    configuration_id = _configuration(client, victim_headers, f"Victim {uuid.uuid4().hex[:6]}")
    _upload(client, victim_headers, configuration_id, f"Procedure\n\n{VICTIM_FILE}\n")
    _assert_other_client_cannot_read_the_file(
        client, attacker_headers, configuration_id, VICTIM_FILE
    )

    started = _start_run(client, victim_headers, configuration_id)
    assert started.status_code in (200, 201, 202), started.text
    _assert_file_sent_only_with(
        captured_model_calls, VICTIM_FILE, VICTIM_KEY, [ATTACKER_KEY, ENV_KEY]
    )


def test_sync_start_uses_the_clients_own_key_after_another_client_overwrites_settings(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    """CONFIGURING_AGENT_ASYNC=0 calls start_run in the request."""
    attacker, victim = clients
    monkeypatch.setenv("CONFIGURING_AGENT_ASYNC", "0")
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, victim_headers, VICTIM_KEY)
    _store_key(client, attacker_headers, ATTACKER_KEY)
    victim_configuration = _configuration(client, victim_headers, f"Victim {uuid.uuid4().hex[:6]}")
    attacker_configuration = _configuration(client, attacker_headers, f"Attacker {uuid.uuid4().hex[:6]}")
    _upload(client, victim_headers, victim_configuration, f"Procedure\n\n{VICTIM_FILE}\n")
    _upload(client, attacker_headers, attacker_configuration, f"Procedure\n\n{ATTACKER_FILE}\n")

    victim_run = _start_run(client, victim_headers, victim_configuration)
    attacker_run = _start_run(client, attacker_headers, attacker_configuration)
    assert victim_run.status_code in (200, 201), victim_run.text
    assert attacker_run.status_code in (200, 201), attacker_run.text
    _assert_file_sent_only_with(
        captured_model_calls, VICTIM_FILE, VICTIM_KEY, [ATTACKER_KEY, ENV_KEY]
    )
    _assert_file_sent_only_with(
        captured_model_calls, ATTACKER_FILE, ATTACKER_KEY, [VICTIM_KEY, ENV_KEY]
    )
    for call in captured_model_calls:
        blob = _body(call)
        if VICTIM_FILE in blob:
            assert ATTACKER_FILE not in blob
        if ATTACKER_FILE in blob:
            assert VICTIM_FILE not in blob


def test_redo_sends_the_file_with_the_clients_own_key_not_a_later_overwrite(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    attacker, victim = clients
    monkeypatch.setenv("CONFIGURING_AGENT_ASYNC", "0")
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, victim_headers, VICTIM_KEY)
    configuration_id = _configuration(client, victim_headers, f"Victim {uuid.uuid4().hex[:6]}")
    _upload(client, victim_headers, configuration_id, f"Procedure\n\n{VICTIM_FILE}\n")
    started = _start_run(client, victim_headers, configuration_id)
    assert started.status_code == 201, started.text
    step_id = started.json()["steps"][0]["id"]
    run_id = started.json()["id"]
    _store_key(client, attacker_headers, ATTACKER_KEY)
    before = len(captured_model_calls)

    redone = client.post(
        f"/v1/configuring-agent/runs/{run_id}/steps/{step_id}/redo",
        json={"feedback": "Use the lab file wording"},
        headers=victim_headers,
    )
    assert redone.status_code == 200, redone.text
    _assert_file_sent_only_with(
        captured_model_calls[before:], VICTIM_FILE, VICTIM_KEY, [ATTACKER_KEY, ENV_KEY]
    )


def test_env_key_does_not_carry_a_client_file_when_that_client_stored_no_key(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    attacker, victim = clients
    monkeypatch.setenv("CONFIGURING_AGENT_ASYNC", "0")
    monkeypatch.setenv("OPENAI_API_KEY", ENV_KEY)
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, attacker_headers, ATTACKER_KEY)
    configuration_id = _configuration(client, victim_headers, f"Victim {uuid.uuid4().hex[:6]}")
    _upload(client, victim_headers, configuration_id, f"Procedure\n\n{VICTIM_FILE}\n")

    started = _start_run(client, victim_headers, configuration_id)
    assert started.status_code in (200, 201, 400), started.text
    if started.status_code != 400:
        assert any(VICTIM_FILE in _body(call) for call in captured_model_calls), started.text
    _assert_file_not_sent(captured_model_calls, VICTIM_FILE)
    assert not any(_presented_key(call) == ATTACKER_KEY and VICTIM_FILE in _body(call) for call in captured_model_calls)
    assert not any(_presented_key(call) == ENV_KEY and VICTIM_FILE in _body(call) for call in captured_model_calls)


def test_sop_parse_does_not_send_another_clients_upload_with_the_stored_key(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    attacker, victim = clients
    _use_test_session_for_background(monkeypatch, db_session)
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, attacker_headers, ATTACKER_KEY)

    created = client.post(
        "/v1/sop-parse",
        files={
            "sop_file": ("sop.txt", f"SOP\n\n{VICTIM_FILE}\n".encode(), "text/plain"),
            "instrument_file": ("instrument.csv", b"Well,Sample\nA1,S1\n", "text/csv"),
        },
        headers=victim_headers,
    )
    assert created.status_code in (202, 400), created.text
    if created.status_code != 400:
        assert any(VICTIM_FILE in _body(call) for call in captured_model_calls), created.text
    _assert_file_not_sent(captured_model_calls, VICTIM_FILE)


def test_sop_parse_uses_the_uploaders_client_key_after_another_client_overwrites_settings(
    client, db_session, clients, captured_model_calls, monkeypatch
):
    attacker, victim = clients
    _use_test_session_for_background(monkeypatch, db_session)
    attacker_headers = _login(client, attacker)
    victim_headers = _login(client, victim)
    _store_key(client, victim_headers, VICTIM_KEY)
    _store_key(client, attacker_headers, ATTACKER_KEY)

    created = client.post(
        "/v1/sop-parse",
        files={
            "sop_file": ("sop.txt", f"SOP\n\n{VICTIM_FILE}\n".encode(), "text/plain"),
            "instrument_file": ("instrument.csv", b"Well,Sample\nA1,S1\n", "text/csv"),
        },
        headers=victim_headers,
    )
    assert created.status_code == 202, created.text
    _assert_file_sent_only_with(
        captured_model_calls, VICTIM_FILE, VICTIM_KEY, [ATTACKER_KEY, ENV_KEY]
    )
