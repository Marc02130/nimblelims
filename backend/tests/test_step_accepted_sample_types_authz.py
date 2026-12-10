"""Step accepted-sample-type reads must follow the same gate as the update.

These tests fail while a signed-in client can read
``eln_process_definition_step_accepted_sample_types``. They pass once the
GET requires ``experiment:manage``, the step in the path belongs to the
definition in the path, and the table policy hides the rows from a client
role and from a session whose user id was never set.

Not covered here, because those callers do not return the allow-list and
already require a stronger permission than a signed-in client:

- ``POST /v1/routing-map`` and ``PATCH /v1/routing-map/{id}`` (``config:edit``)
  call ``list_step_accepted_types`` while saving a map.
- ``POST /v1/asked-for/{id}/route`` (``test:assign``) uses the list only to
  accept or refuse a sample, and the refusal text does not include type ids.
- ``GET /v1/eln-process-definitions/{id}`` (``experiment:manage``) may copy
  the last step's types into ``emerging_sample_type_ids``.
- ``assert_instance_step_accepts_current_type`` refuses a start with a fixed
  sentence and does not return the ids.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.security import create_access_token, get_password_hash
from models.list import ListEntry
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant
from tests.test_work_order_p2 import (
    _auth,
    _create_lims_run_definition,
    _create_map,
    p2_seed as _build_p2_seed,
)


@pytest.fixture
def p2_seed(db_session, test_admin_user):
    # pytest wraps fixture functions so they cannot be called. The original
    # builder is the same seed the routing tests use.
    return _build_p2_seed.__pytest_wrapped__.obj(db_session, test_admin_user)

# Column is NOT NULL. Nobody signs in with this value.
_UNUSED_SECRET = "placeholder"


def _token_for(user: User, role_name: str, permissions: list[str]) -> str:
    return create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": permissions,
        }
    )


def _seat(db_session, org_id, role_name: str, permissions: list[str]) -> str:
    role = _get_or_create(db_session, Role, role_name, role_name)
    granted = [
        _get_or_create(db_session, Permission, name, name) for name in permissions
    ]
    _grant(db_session, role, granted)
    stamp = uuid.uuid4().hex[:8]
    user = User(
        name=f"{role_name} {stamp}",
        username=f"seat-{stamp}",
        email=f"seat-{stamp}@example.com",
        password_hash=get_password_hash(_UNUSED_SECRET),
        role_id=role.id,
        client_id=org_id,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.commit()
    return _token_for(user, role_name, permissions)


def _types_url(definition_id: str, step_id: str) -> str:
    return (
        f"/v1/eln-process-definitions/{definition_id}"
        f"/steps/{step_id}/accepted-sample-types"
    )


@pytest.fixture
def catalog(client, admin_token, p2_seed, db_session):
    """Two-step route whose asked-for allow-list is not on the routing map.

    The first LIMS Run accepts the inbound type, which the map copies onto
    ``sample_type_id``. The asked-for step accepts a different type. A decoy
    definition accepts a third type so a read of the wrong definition cannot
    be confused with a read of the right one.
    """
    tissue = ListEntry(
        list_id=p2_seed["sample_type"].list_id,
        name=f"Tissue {uuid.uuid4().hex[:8]}",
        description="decoy type",
    )
    db_session.add(tissue)
    db_session.commit()

    created = client.post(
        "/v1/eln-process-definitions",
        json={
            "name": f"SOP allow-list {uuid.uuid4().hex[:8]}",
            "steps": [
                {
                    "analysis_id": str(p2_seed["analysis_a"].id),
                    "step_kind": "lims_run",
                    "execution_mode": "lims_run",
                    "name": "Inbound",
                    "sort_order": 0,
                },
                {
                    "analysis_id": str(p2_seed["analysis_b"].id),
                    "step_kind": "lims_run",
                    "execution_mode": "lims_run",
                    "name": "Asked for",
                    "sort_order": 1,
                },
            ],
        },
        headers=_auth(admin_token),
    )
    assert created.status_code == 201, created.text
    definition = created.json()
    steps = sorted(definition["steps"], key=lambda row: row["sort_order"])
    first_id = steps[0]["id"]
    asked_id = steps[1]["id"]
    inbound = str(p2_seed["sample_type"].id)
    secret = str(p2_seed["dna_type"].id)

    for step_id, type_id in ((first_id, inbound), (asked_id, secret)):
        saved = client.put(
            _types_url(definition["id"], step_id),
            json={"sample_type_ids": [type_id]},
            headers=_auth(admin_token),
        )
        assert saved.status_code == 200, saved.text

    decoy = _create_lims_run_definition(
        client, admin_token, p2_seed["analysis_a"].id
    )
    decoy_saved = client.put(
        _types_url(decoy["id"], decoy["steps"][0]["id"]),
        json={"sample_type_ids": [str(tissue.id)]},
        headers=_auth(admin_token),
    )
    assert decoy_saved.status_code == 200, decoy_saved.text

    mapped = _create_map(
        client,
        admin_token,
        asked_for_step_id=asked_id,
        definition_id=definition["id"],
    )
    assert mapped.status_code == 201, mapped.text
    assert {row["sample_type_id"] for row in mapped.json()} == {inbound}
    assert {row["asked_for_step_id"] for row in mapped.json()} == {asked_id}

    return {
        "definition_id": definition["id"],
        "first_step_id": first_id,
        "asked_for_step_id": asked_id,
        "inbound_type_id": inbound,
        "secret_type_id": secret,
        "decoy_definition_id": decoy["id"],
        "decoy_step_id": decoy["steps"][0]["id"],
        "decoy_type_id": str(tissue.id),
    }


def test_client_cannot_read_asked_for_allow_list(
    client, client_user_token, catalog
):
    """Attack path: routing map yields the step id; the allow-list stays hidden.

    The definition id on the second call is a different definition. The read
    has to refuse that pair, and it also has to refuse the matching pair,
    because a client does not have ``experiment:manage``.
    """
    listed = client.get("/v1/routing-map", headers=_auth(client_user_token))
    assert listed.status_code == 200, listed.text
    copied = next(
        row
        for row in listed.json()
        if row["asked_for_step_id"] == catalog["asked_for_step_id"]
    )
    assert copied["sample_type_id"] != catalog["secret_type_id"]
    step_id = copied["asked_for_step_id"]

    matched = client.get(
        _types_url(catalog["definition_id"], step_id),
        headers=_auth(client_user_token),
    )
    assert matched.status_code == 403, matched.text
    assert catalog["secret_type_id"] not in matched.text

    mismatched = client.get(
        _types_url(catalog["decoy_definition_id"], step_id),
        headers=_auth(client_user_token),
    )
    assert mismatched.status_code == 403, mismatched.text
    assert catalog["secret_type_id"] not in mismatched.text

    inbound = client.get(
        _types_url(catalog["definition_id"], catalog["first_step_id"]),
        headers=_auth(client_user_token),
    )
    assert inbound.status_code == 403, inbound.text
    assert catalog["inbound_type_id"] not in inbound.text


def test_config_edit_cannot_read_allow_list(client, catalog, db_session, test_org):
    """The update requires experiment:manage. config:edit is not that check."""
    token = _seat(db_session, test_org.id, "Config Editor", ["config:edit"])
    response = client.get(
        _types_url(catalog["definition_id"], catalog["asked_for_step_id"]),
        headers=_auth(token),
    )
    assert response.status_code == 403, response.text
    assert catalog["secret_type_id"] not in response.text


def test_experiment_manage_read_is_bound_to_the_path_definition(
    client, catalog, db_session, test_org
):
    """A manager may read the step that belongs to the definition in the URL.

    Swapping either id has to miss. Authorizing the definition and then
    loading whatever step id was supplied, or authorizing the step and then
    ignoring the definition, both return the other allow-list.
    """
    token = _seat(
        db_session, test_org.id, "Bench Reader", ["experiment:manage"]
    )
    matched = client.get(
        _types_url(catalog["definition_id"], catalog["asked_for_step_id"]),
        headers=_auth(token),
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["sample_type_ids"] == [catalog["secret_type_id"]]

    other_definition = client.get(
        _types_url(catalog["decoy_definition_id"], catalog["asked_for_step_id"]),
        headers=_auth(token),
    )
    assert other_definition.status_code == 404, other_definition.text
    assert catalog["secret_type_id"] not in other_definition.text

    other_step = client.get(
        _types_url(catalog["definition_id"], catalog["decoy_step_id"]),
        headers=_auth(token),
    )
    assert other_step.status_code == 404, other_step.text
    assert catalog["decoy_type_id"] not in other_step.text


def test_client_cannot_replace_allow_list(
    client, client_user_token, admin_token, catalog
):
    rejected = client.put(
        _types_url(catalog["definition_id"], catalog["asked_for_step_id"]),
        json={"sample_type_ids": [catalog["inbound_type_id"]]},
        headers=_auth(client_user_token),
    )
    assert rejected.status_code == 403, rejected.text
    still = client.get(
        _types_url(catalog["definition_id"], catalog["asked_for_step_id"]),
        headers=_auth(admin_token),
    )
    assert still.status_code == 200, still.text
    assert still.json()["sample_type_ids"] == [catalog["secret_type_id"]]


def test_anonymous_read_is_rejected(client, catalog):
    response = client.get(
        _types_url(catalog["definition_id"], catalog["asked_for_step_id"])
    )
    assert response.status_code == 401, response.text
    assert catalog["secret_type_id"] not in response.text


def test_client_cannot_read_process_definition(client, client_user_token, catalog):
    """The definition catalog is already behind experiment:manage."""
    response = client.get(
        f"/v1/eln-process-definitions/{catalog['definition_id']}",
        headers=_auth(client_user_token),
    )
    assert response.status_code == 403, response.text
    assert catalog["secret_type_id"] not in response.text


def _rows_as_lims_app(engine, user_id: str, step_id: str) -> list[str]:
    """SELECT as the API role. A pooled SET ROLE would leak into later tests."""
    url = engine.url.render_as_string(hide_password=False)
    isolated = create_engine(url, poolclass=NullPool)
    try:
        with isolated.connect() as conn:
            conn.execute(text("SET ROLE lims_app"))
            conn.execute(
                text("SELECT set_config('app.current_user_id', :user_id, true)"),
                {"user_id": user_id},
            )
            rows = conn.execute(
                text(
                    "SELECT sample_type_id::text "
                    "FROM eln_process_definition_step_accepted_sample_types "
                    "WHERE step_id = :step_id"
                ),
                {"step_id": step_id},
            ).fetchall()
            conn.rollback()
            return [row[0] for row in rows]
    finally:
        isolated.dispose()


@pytest.fixture(scope="module")
def policy_world(migrated_engine):
    """One allow-list row on the migrated schema, visible to the superuser."""
    stamp = uuid.uuid4().hex[:8]
    ids = {
        "client_org": str(uuid.uuid4()),
        "client_user": str(uuid.uuid4()),
        "tech_user": str(uuid.uuid4()),
        "stranger_user": str(uuid.uuid4()),
        "stranger_role": str(uuid.uuid4()),
        "type_list": str(uuid.uuid4()),
        "secret_type": str(uuid.uuid4()),
        "analysis": str(uuid.uuid4()),
        "definition": str(uuid.uuid4()),
        "step": str(uuid.uuid4()),
        "accepted": str(uuid.uuid4()),
    }
    password_hash = get_password_hash(_UNUSED_SECRET)
    with migrated_engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        client_role = conn.execute(
            text("SELECT id::text FROM roles WHERE name = 'Client'")
        ).scalar_one()
        tech_role = conn.execute(
            text("SELECT id::text FROM roles WHERE name = 'Lab Technician'")
        ).scalar_one()
        client_perm = conn.execute(
            text(
                """
                SELECT count(*) FROM role_permissions rp
                JOIN roles r ON r.id = rp.role_id
                JOIN permissions p ON p.id = rp.permission_id
                WHERE r.name = 'Client' AND p.name = 'experiment:manage'
                """
            )
        ).scalar_one()
        tech_perm = conn.execute(
            text(
                """
                SELECT count(*) FROM role_permissions rp
                JOIN roles r ON r.id = rp.role_id
                JOIN permissions p ON p.id = rp.permission_id
                WHERE r.name = 'Lab Technician' AND p.name = 'experiment:manage'
                """
            )
        ).scalar_one()
        assert client_perm == 0
        assert tech_perm == 1
        forced = conn.execute(
            text(
                "SELECT relforcerowsecurity FROM pg_class "
                "WHERE relname = 'eln_process_definition_step_accepted_sample_types'"
            )
        ).scalar_one()
        assert forced is True

        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, active, billing_info)
                VALUES (:id, :name, true, '{}'::jsonb)
                """
            ),
            {"id": ids["client_org"], "name": f"Portal {stamp}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO roles (id, name, description, active)
                VALUES (:id, :name, '', true)
                """
            ),
            {"id": ids["stranger_role"], "name": f"Read Only {stamp}"},
        )
        for user_id, role_id, username in (
            (ids["client_user"], client_role, f"portal-{stamp}"),
            (ids["tech_user"], tech_role, f"tech-{stamp}"),
            (ids["stranger_user"], ids["stranger_role"], f"guest-{stamp}"),
        ):
            conn.execute(
                text(
                    """
                    INSERT INTO users (
                        id, name, username, email, password_hash, role_id,
                        client_id, active, must_change_password, password_epoch
                    )
                    VALUES (
                        :id, :name, :username, :email, :password_hash, :role_id,
                        :client_id, true, false, 0
                    )
                    """
                ),
                {
                    "id": user_id,
                    "name": username,
                    "username": username,
                    "email": f"{username}@example.com",
                    "password_hash": password_hash,
                    "role_id": role_id,
                    "client_id": ids["client_org"],
                },
            )
        conn.execute(
            text(
                """
                INSERT INTO lists (id, name, active)
                VALUES (:id, :name, true)
                """
            ),
            {"id": ids["type_list"], "name": f"Types {stamp}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO list_entries (id, name, active, list_id)
                VALUES (:id, :name, true, :list_id)
                """
            ),
            {
                "id": ids["secret_type"],
                "name": f"Secret type {stamp}",
                "list_id": ids["type_list"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO analyses (id, name, active, created_by)
                VALUES (:id, :name, true, :user_id)
                """
            ),
            {
                "id": ids["analysis"],
                "name": f"Assay {stamp}",
                "user_id": ids["tech_user"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO eln_process_definitions (id, name, active, created_by)
                VALUES (:id, :name, true, :user_id)
                """
            ),
            {
                "id": ids["definition"],
                "name": f"SOP {stamp}",
                "user_id": ids["tech_user"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO eln_process_definition_steps (
                    id, process_definition_id, step_kind, execution_mode,
                    analysis_id, name, sort_order, created_by
                )
                VALUES (
                    :id, :definition_id, 'lims_run', 'lims_run',
                    :analysis_id, 'Asked for', 0, :user_id
                )
                """
            ),
            {
                "id": ids["step"],
                "definition_id": ids["definition"],
                "analysis_id": ids["analysis"],
                "user_id": ids["tech_user"],
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO eln_process_definition_step_accepted_sample_types (
                    id, step_id, sample_type_id
                )
                VALUES (:id, :step_id, :type_id)
                """
            ),
            {
                "id": ids["accepted"],
                "step_id": ids["step"],
                "type_id": ids["secret_type"],
            },
        )
        visible = conn.execute(
            text(
                "SELECT count(*) FROM eln_process_definition_step_accepted_sample_types "
                "WHERE id = :id"
            ),
            {"id": ids["accepted"]},
        ).scalar_one()
        assert visible == 1
        conn.commit()

    ids["step_id"] = ids["step"]
    yield ids

    with migrated_engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("SET LOCAL row_security = off"))
        conn.execute(
            text(
                "DELETE FROM eln_process_definition_step_accepted_sample_types "
                "WHERE id = :id"
            ),
            {"id": ids["accepted"]},
        )
        conn.execute(
            text("DELETE FROM eln_process_definition_steps WHERE id = :id"),
            {"id": ids["step"]},
        )
        conn.execute(
            text("DELETE FROM eln_process_definitions WHERE id = :id"),
            {"id": ids["definition"]},
        )
        conn.execute(
            text("DELETE FROM analyses WHERE id = :id"),
            {"id": ids["analysis"]},
        )
        conn.execute(
            text("DELETE FROM list_entries WHERE id = :id"),
            {"id": ids["secret_type"]},
        )
        conn.execute(
            text("DELETE FROM lists WHERE id = :id"),
            {"id": ids["type_list"]},
        )
        conn.execute(
            text("DELETE FROM users WHERE id IN (:client_user, :tech_user, :stranger_user)"),
            ids,
        )
        conn.execute(
            text("DELETE FROM roles WHERE id = :id"),
            {"id": ids["stranger_role"]},
        )
        conn.execute(
            text("DELETE FROM clients WHERE id = :id"),
            {"id": ids["client_org"]},
        )
        conn.commit()


def test_client_role_cannot_select_allow_list(migrated_engine, policy_world):
    rows = _rows_as_lims_app(
        migrated_engine, policy_world["client_user"], policy_world["step"]
    )
    assert rows == []


def test_signed_in_role_without_experiment_access_cannot_select(
    migrated_engine, policy_world
):
    """Denying only the role named Client would leave every other user id open."""
    rows = _rows_as_lims_app(
        migrated_engine, policy_world["stranger_user"], policy_world["step"]
    )
    assert rows == []


def test_unset_user_cannot_select_allow_list(migrated_engine, policy_world):
    """current_user_id() is never null. A blank setting is the zero UUID."""
    rows = _rows_as_lims_app(
        migrated_engine,
        "00000000-0000-0000-0000-000000000000",
        policy_world["step"],
    )
    assert rows == []


def test_lab_technician_can_select_allow_list(migrated_engine, policy_world):
    rows = _rows_as_lims_app(
        migrated_engine, policy_world["tech_user"], policy_world["step"]
    )
    assert rows == [policy_world["secret_type"]]
