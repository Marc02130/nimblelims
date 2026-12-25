"""Method-parameter catalog is readable by any signed-in user.

These tests are the spec for that hole. They fail while the read stays open
and pass once a client-portal session, and any other signed-in user without a
lab grant, is refused both by the HTTP route and by the database policy.

The seeded Client role holds leftover ``test:assign`` (migration 0013 falls
back to it because ``test:read`` was never created). That grant is not a
license to read method setup. A lab technician with ``test:assign``, and a
configuration editor with ``config:edit``, still can read, and only the
analysis they asked for.

POST /v1/asked-for is not a second copy of this read. ``deny_client_write``
runs before ``validate_params``, and that route already requires
``test:assign``. No other HTTP handler queries ``analysis_param_defs``.
"""
from __future__ import annotations

import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash
from models.analysis import Analysis
from models.asked_for import AnalysisParamDef
from models.user import Permission, Role, User, role_permissions

# Assay catalog values. Not credentials.
ALPHA_KEY = "method-secret-alpha"
ALPHA_UNIT = "secret-unit-alpha"
ALPHA_ALLOWED = ["secret-choice-alpha"]
BETA_KEY = "method-secret-beta"
BETA_UNIT = "secret-unit-beta"
BETA_ALLOWED = ["secret-choice-beta"]

# Placeholder only. Tests mint a bearer token and never sign in with this.
_PLACEHOLDER_SECRET = "placeholder-not-a-secret"

_RLS_ERRORS = (DBAPIError, IntegrityError, ProgrammingError)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _get_or_create(session: Session, model, name: str, description: str):
    obj = session.query(model).filter(model.name == name).one_or_none()
    if obj is None:
        obj = model(name=name, description=description)
        session.add(obj)
        session.flush()
    return obj


def _grant(session: Session, role: Role, perm_names: list[str]) -> None:
    for name in perm_names:
        perm = _get_or_create(session, Permission, name, name)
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


def _user(
    session: Session,
    org_id,
    *,
    role_name: str,
    username: str,
    perm_names: list[str],
) -> tuple[User, str]:
    role = _get_or_create(session, Role, role_name, role_name)
    _grant(session, role, perm_names)
    user = User(
        name=username,
        username=username,
        email=f"{username}-{uuid4().hex[:8]}@example.com",
        password_hash=get_password_hash(_PLACEHOLDER_SECRET),
        role_id=role.id,
        client_id=org_id,
        must_change_password=False,
        password_epoch=0,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    token = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": perm_names,
        }
    )
    return user, token


def _put_defs(client: TestClient, token: str, analysis_id, item: dict) -> None:
    response = client.put(
        f"/analyses/{analysis_id}/param-defs",
        json={"items": [item]},
        headers=_auth(token),
    )
    assert response.status_code == 200, response.text


def _item(key: str, unit: str, allowed: list[str]) -> dict:
    return {
        "key": key,
        "data_type": "text",
        "unit": unit,
        "required": True,
        "allowed_values": allowed,
        "sort_order": 1,
    }


@pytest.fixture
def catalog(client: TestClient, admin_token: str, db_session: Session, test_admin_user, test_org):
    """Two assays with distinct method parameters, plus the callers under test."""
    alpha = Analysis(
        name=f"Assay-Alpha-{uuid4().hex[:8]}",
        description="Alpha method",
        active=True,
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    beta = Analysis(
        name=f"Assay-Beta-{uuid4().hex[:8]}",
        description="Beta method",
        active=True,
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add_all([alpha, beta])
    db_session.commit()

    _put_defs(client, admin_token, alpha.id, _item(ALPHA_KEY, ALPHA_UNIT, ALPHA_ALLOWED))
    _put_defs(client, admin_token, beta.id, _item(BETA_KEY, BETA_UNIT, BETA_ALLOWED))

    # Migration 0013 grants Client these names. test:read and project:read
    # were never inserted, so the fallbacks are test:assign and project:manage.
    # result:read is added later by 0032 and does not remove the fallbacks.
    portal, portal_token = _user(
        db_session,
        test_org.id,
        role_name="Client",
        username=f"portal-{uuid4().hex[:6]}",
        perm_names=[
            "sample:read",
            "test:assign",
            "result:review",
            "result:read",
            "project:manage",
            "batch:read",
        ],
    )
    reader, reader_token = _user(
        db_session,
        test_org.id,
        role_name="Portal Reader",
        username=f"reader-{uuid4().hex[:6]}",
        perm_names=["sample:read"],
    )
    tech, tech_token = _user(
        db_session,
        test_org.id,
        role_name="Lab Technician",
        username=f"tech-{uuid4().hex[:6]}",
        perm_names=["test:assign", "sample:read"],
    )
    editor, editor_token = _user(
        db_session,
        test_org.id,
        role_name="Configuration Editor",
        username=f"editor-{uuid4().hex[:6]}",
        perm_names=["config:edit", "sample:read"],
    )
    return {
        "alpha_id": str(alpha.id),
        "beta_id": str(beta.id),
        "portal": portal,
        "portal_token": portal_token,
        "reader_token": reader_token,
        "tech_token": tech_token,
        "editor_token": editor_token,
    }


def _listed_ids(client: TestClient, token: str) -> list[str]:
    response = client.get("/analyses", params={"size": 500}, headers=_auth(token))
    assert response.status_code == 200, response.text
    body = response.json()
    return [row["id"] for row in body["analyses"]]


def _assert_catalog_hidden(response, *needles: str) -> None:
    assert response.status_code == 403, response.text
    for needle in needles:
        assert needle not in response.text


def _assert_one_catalog(response, analysis_id: str, key: str, unit: str, allowed: list[str], absent: str) -> None:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["analysis_id"] == analysis_id
    assert item["key"] == key
    assert item["data_type"] == "text"
    assert item["unit"] == unit
    assert item["required"] is True
    assert item["allowed_values"] == allowed
    assert absent not in response.text


class TestParamDefHttpRead:
    def test_client_portal_reads_catalog_for_any_listed_analysis(
        self, client: TestClient, catalog, db_session: Session
    ):
        """Attack path: sign in as Client, copy an analysis id, read its defs."""
        listed = _listed_ids(client, catalog["portal_token"])
        assert catalog["alpha_id"] in listed
        assert catalog["beta_id"] in listed

        before = db_session.query(AnalysisParamDef).count()
        for analysis_id in (catalog["alpha_id"], catalog["beta_id"]):
            response = client.get(
                f"/analyses/{analysis_id}/param-defs",
                headers=_auth(catalog["portal_token"]),
            )
            _assert_catalog_hidden(
                response,
                ALPHA_KEY,
                ALPHA_UNIT,
                ALPHA_ALLOWED[0],
                BETA_KEY,
                BETA_UNIT,
                BETA_ALLOWED[0],
            )
        assert db_session.query(AnalysisParamDef).count() == before

    def test_signed_in_user_without_lab_grant_cannot_read_catalog(
        self, client: TestClient, catalog, db_session: Session
    ):
        before = db_session.query(AnalysisParamDef).count()
        response = client.get(
            f"/analyses/{catalog['beta_id']}/param-defs",
            headers=_auth(catalog["reader_token"]),
        )
        _assert_catalog_hidden(response, BETA_KEY, BETA_UNIT, BETA_ALLOWED[0], ALPHA_KEY)
        assert db_session.query(AnalysisParamDef).count() == before

    def test_anonymous_request_is_rejected(self, client: TestClient, catalog):
        response = client.get(f"/analyses/{catalog['alpha_id']}/param-defs")
        assert response.status_code == 401, response.text
        assert ALPHA_KEY not in response.text

    def test_lab_technician_reads_only_the_requested_analysis(
        self, client: TestClient, catalog
    ):
        response = client.get(
            f"/analyses/{catalog['beta_id']}/param-defs",
            headers=_auth(catalog["tech_token"]),
        )
        _assert_one_catalog(
            response,
            catalog["beta_id"],
            BETA_KEY,
            BETA_UNIT,
            BETA_ALLOWED,
            ALPHA_KEY,
        )

    def test_config_edit_reads_only_the_requested_analysis(
        self, client: TestClient, catalog
    ):
        response = client.get(
            f"/analyses/{catalog['alpha_id']}/param-defs",
            headers=_auth(catalog["editor_token"]),
        )
        _assert_one_catalog(
            response,
            catalog["alpha_id"],
            ALPHA_KEY,
            ALPHA_UNIT,
            ALPHA_ALLOWED,
            BETA_KEY,
        )


def _lookup_user(conn, username: str) -> dict:
    row = conn.execute(
        text(
            """
            SELECT u.id AS user_id, r.name AS role_name
            FROM users u
            JOIN roles r ON r.id = u.role_id
            WHERE u.username = :username
            """
        ),
        {"username": username},
    ).mappings().one()
    perms = conn.execute(
        text(
            """
            SELECT p.name
            FROM users u
            JOIN role_permissions rp ON rp.role_id = u.role_id
            JOIN permissions p ON p.id = rp.permission_id
            WHERE u.username = :username
            """
        ),
        {"username": username},
    ).scalars().all()
    return {"id": row["user_id"], "role": row["role_name"], "perms": set(perms)}


def _seed_policy_rows(conn) -> dict:
    admin = _lookup_user(conn, "admin")
    client_user = _lookup_user(conn, "client")
    tech = _lookup_user(conn, "lab-tech")
    editor = _lookup_user(conn, "config-editor")
    assert client_user["role"] == "Client"
    assert "test:assign" in client_user["perms"]
    assert "config:edit" not in client_user["perms"]
    assert tech["role"] == "Lab Technician"
    assert "test:assign" in tech["perms"]
    assert "config:edit" not in tech["perms"]
    assert "config:edit" in editor["perms"]
    assert "test:assign" not in editor["perms"]
    assert admin["role"] == "Administrator"

    reader_role = uuid4()
    reader_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO roles (id, name, description, active, created_at, modified_at)
            VALUES (:id, :name, 'sample:read only', true, NOW(), NOW())
            """
        ),
        {"id": reader_role, "name": f"sample-read-{reader_role.hex[:8]}"},
    )
    conn.execute(
        text(
            """
            INSERT INTO role_permissions (role_id, permission_id)
            SELECT :role_id, p.id FROM permissions p WHERE p.name = 'sample:read'
            """
        ),
        {"role_id": reader_role},
    )
    conn.execute(
        text(
            """
            INSERT INTO users (
                id, name, username, email, password_hash, role_id, client_id,
                active, created_at, modified_at, must_change_password, password_epoch
            )
            VALUES (
                :id, 'Sample Reader', :username, :email, :password_hash, :role_id,
                '00000000-0000-0000-0000-000000000001',
                true, NOW(), NOW(), false, 0
            )
            """
        ),
        {
            "id": reader_id,
            "username": f"sample-read-{reader_id.hex[:8]}",
            "email": f"sample-read-{reader_id.hex[:8]}@example.com",
            "password_hash": get_password_hash(_PLACEHOLDER_SECRET),
            "role_id": reader_role,
        },
    )

    analysis_id = uuid4()
    conn.execute(
        text(
            """
            INSERT INTO analyses (
                id, name, active, created_at, modified_at, created_by, modified_by
            )
            VALUES (:id, :name, true, NOW(), NOW(), :user_id, :user_id)
            """
        ),
        {
            "id": analysis_id,
            "name": f"rls-assay-{analysis_id.hex[:8]}",
            "user_id": admin["id"],
        },
    )
    conn.execute(
        text(
            """
            INSERT INTO analysis_param_defs (
                analysis_id, key, data_type, unit, required, allowed_values,
                sort_order, active, created_by, modified_by
            )
            VALUES (
                :analysis_id, :key, 'text', :unit, true, CAST(:allowed AS jsonb),
                1, true, :user_id, :user_id
            )
            """
        ),
        {
            "analysis_id": analysis_id,
            "key": ALPHA_KEY,
            "unit": ALPHA_UNIT,
            "allowed": json.dumps(ALPHA_ALLOWED),
            "user_id": admin["id"],
        },
    )
    return {
        "analysis_id": analysis_id,
        "reader_id": reader_id,
        "reader_role": reader_role,
        "client_id": client_user["id"],
        "tech_id": tech["id"],
        "editor_id": editor["id"],
        "admin_id": admin["id"],
    }


def _cleanup_policy_rows(conn, seeded: dict) -> None:
    conn.execute(text("RESET ROLE"))
    conn.execute(
        text("DELETE FROM analysis_param_defs WHERE analysis_id = :id"),
        {"id": seeded["analysis_id"]},
    )
    conn.execute(
        text("DELETE FROM analyses WHERE id = :id"),
        {"id": seeded["analysis_id"]},
    )
    conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": seeded["reader_id"]})
    conn.execute(
        text("DELETE FROM role_permissions WHERE role_id = :id"),
        {"id": seeded["reader_role"]},
    )
    conn.execute(text("DELETE FROM roles WHERE id = :id"), {"id": seeded["reader_role"]})


@pytest.fixture
def policy_rows(migrated_engine):
    with migrated_engine.begin() as conn:
        conn.execute(text("RESET ROLE"))
        seeded = _seed_policy_rows(conn)
    try:
        yield seeded
    finally:
        with migrated_engine.begin() as conn:
            _cleanup_policy_rows(conn, seeded)


def _select_catalog(conn, analysis_id, user_id):
    conn.execute(text("RESET ROLE"))
    conn.execute(text("SET ROLE app_test_role"))
    if user_id is None:
        conn.execute(text("SELECT set_config('app.current_user_id', '', true)"))
    else:
        conn.execute(
            text("SELECT set_config('app.current_user_id', :user_id, true)"),
            {"user_id": str(user_id)},
        )
    seen_user = conn.execute(text("SELECT current_user_id()")).scalar()
    rows = conn.execute(
        text(
            """
            SELECT key, data_type, unit, required, allowed_values::text AS allowed_values
            FROM analysis_param_defs
            WHERE analysis_id = :analysis_id
            """
        ),
        {"analysis_id": analysis_id},
    ).mappings().all()
    conn.execute(text("RESET ROLE"))
    return seen_user, rows


def _assert_hidden(seen_user, rows) -> None:
    assert seen_user is not None
    assert rows == []


def _assert_visible(rows) -> None:
    assert len(rows) == 1
    row = rows[0]
    assert row["key"] == ALPHA_KEY
    assert row["data_type"] == "text"
    assert row["unit"] == ALPHA_UNIT
    assert row["required"] is True
    assert ALPHA_ALLOWED[0] in row["allowed_values"]


class TestParamDefRowPolicy:
    def test_client_session_cannot_read_method_parameters(self, migrated_engine, policy_rows):
        with migrated_engine.begin() as conn:
            seen_user, rows = _select_catalog(
                conn, policy_rows["analysis_id"], policy_rows["client_id"]
            )
        _assert_hidden(seen_user, rows)

    def test_blank_user_guc_cannot_read_method_parameters(self, migrated_engine, policy_rows):
        """current_user_id() substitutes a sentinel and never returns null."""
        with migrated_engine.begin() as conn:
            seen_user, rows = _select_catalog(conn, policy_rows["analysis_id"], None)
        assert str(seen_user) == "00000000-0000-0000-0000-000000000000"
        assert rows == []

    def test_sample_read_session_cannot_read_method_parameters(
        self, migrated_engine, policy_rows
    ):
        with migrated_engine.begin() as conn:
            seen_user, rows = _select_catalog(
                conn, policy_rows["analysis_id"], policy_rows["reader_id"]
            )
        _assert_hidden(seen_user, rows)

    def test_lab_roles_read_only_that_analysis(self, migrated_engine, policy_rows):
        other = uuid4()
        with migrated_engine.begin() as conn:
            for user_id in (
                policy_rows["tech_id"],
                policy_rows["editor_id"],
                policy_rows["admin_id"],
            ):
                _seen, rows = _select_catalog(conn, policy_rows["analysis_id"], user_id)
                _assert_visible(rows)
                _other_user, other_rows = _select_catalog(conn, other, user_id)
                assert other_rows == []

    def test_client_session_cannot_insert_method_parameters(self, migrated_engine, policy_rows):
        self._assert_insert_refused(
            migrated_engine, policy_rows, policy_rows["client_id"]
        )

    def test_blank_user_guc_cannot_insert_method_parameters(self, migrated_engine, policy_rows):
        self._assert_insert_refused(migrated_engine, policy_rows, None)

    def _assert_insert_refused(self, migrated_engine, policy_rows, user_id) -> None:
        with pytest.raises(_RLS_ERRORS) as raised:
            with migrated_engine.begin() as conn:
                conn.execute(text("RESET ROLE"))
                conn.execute(text("SET ROLE app_test_role"))
                if user_id is None:
                    conn.execute(text("SELECT set_config('app.current_user_id', '', true)"))
                else:
                    conn.execute(
                        text("SELECT set_config('app.current_user_id', :user_id, true)"),
                        {"user_id": str(user_id)},
                    )
                conn.execute(
                    text(
                        """
                        INSERT INTO analysis_param_defs (
                            analysis_id, key, data_type, unit, required,
                            allowed_values, sort_order, active
                        )
                        VALUES (
                            :analysis_id, :key, 'text', :unit, true,
                            CAST(:allowed AS jsonb), 2, true
                        )
                        """
                    ),
                    {
                        "analysis_id": policy_rows["analysis_id"],
                        "key": BETA_KEY,
                        "unit": BETA_UNIT,
                        "allowed": json.dumps(BETA_ALLOWED),
                    },
                )
        assert "row-level security" in str(raised.value).lower()
        with migrated_engine.begin() as conn:
            conn.execute(text("RESET ROLE"))
            leftover = conn.execute(
                text(
                    """
                    SELECT key FROM analysis_param_defs
                    WHERE analysis_id = :analysis_id AND key = :key
                    """
                ),
                {"analysis_id": policy_rows["analysis_id"], "key": BETA_KEY},
            ).scalar()
        assert leftover is None
