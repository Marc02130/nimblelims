"""Client portal reads must not return instrument or contract-lab analyte synonyms.

These tests call the analyte HTTP routes. They fail while a signed-in user who
lacks laboratory configuration or result-entry permission can read synonym rows.

The Client role under test holds the permissions that migrations actually grant
that role: sample:read (0004), test:assign, result:review, project:manage, and
batch:read (0013 fallbacks, because test:read and project:read are not inserted
before 0013), and result:read (0032). It does not hold config:edit, result:enter,
test:configure, or analysis:manage.

A passing fix refuses GET /analytes/{id}/aliases for that caller (403 or 404)
and omits synonym strings from GET /analytes and GET /analytes/{id}. A user
whose role holds config:edit still receives synonyms, and only for the analyte
id in the path. The check must read permissions from the role stored for that
user. A JWT that claims config:edit for a Client role must still be refused.
Refusing the read must leave every synonym row in place.

POST and DELETE already require config:edit, test:configure, or analysis:manage.
Those tests record that the write gate stays closed. Promotion preview is not
covered: it uses synonyms only as a match key and depends on experiment:manage
(backend/app/routers/lims_runs.py, _run_service).
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash, get_user_permissions
from models.analysis import Analyte, AnalyteAlias
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant

# Distinct from the analyte names so a catalog-name response is not a synonym leak.
LEAD_SYNONYM = "INSTRUMENT_COL_LEAD_UG_L"
ETHANOL_SYNONYM = "CRO_HEADER_ETHANOL_EXPORT"
NEW_SYNONYM = "NEW_INSTRUMENT_COL_NOT_STORED"

CLIENT_ROLE_PERMISSIONS = (
    "sample:read",
    "test:assign",
    "result:review",
    "result:read",
    "project:manage",
    "batch:read",
)

FORGED_LAB_PERMISSIONS = [
    "config:edit",
    "result:enter",
    "test:configure",
    "analysis:manage",
]


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _make_user(
    db: Session,
    *,
    role_name: str,
    permissions: tuple[str, ...],
    label: str,
) -> User:
    role = _get_or_create(db, Role, role_name, f"{role_name} role")
    granted = [
        _get_or_create(db, Permission, name, f"Permission: {name}")
        for name in permissions
    ]
    _grant(db, role, granted)
    org_id = db.query(User).filter(User.username == "admin").one().client_id
    suffix = uuid.uuid4().hex[:8]
    user = User(
        name=f"{label}-{suffix}",
        username=f"{label}-{suffix}",
        email=f"{label}-{suffix}@example.com",
        password_hash=get_password_hash("placeholder"),
        role_id=role.id,
        client_id=org_id,
        must_change_password=False,
        active=True,
    )
    db.add(user)
    db.flush()
    db.refresh(user)
    return user


def _token(user: User, db: Session, *, permissions: list[str] | None = None) -> str:
    claimed = permissions if permissions is not None else get_user_permissions(user, db)
    if user.role is not None:
        role_name = user.role.name
    else:
        role_name = db.query(Role).filter(Role.id == user.role_id).one().name
    return create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": claimed,
        }
    )


def _synonyms_absent(response) -> None:
    body = response.text
    assert LEAD_SYNONYM not in body
    assert ETHANOL_SYNONYM not in body
    assert NEW_SYNONYM not in body


def _stored_aliases(db: Session) -> list[tuple[str, str]]:
    rows = db.query(AnalyteAlias).order_by(AnalyteAlias.alias).all()
    return [(str(row.analyte_id), row.alias) for row in rows]


@pytest.fixture
def synonym_catalog(db_session: Session, test_admin_user):
    lead = Analyte(
        name=f"Lead-{uuid.uuid4().hex[:8]}",
        description="reportable lead",
        active=True,
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    ethanol = Analyte(
        name=f"Ethanol-{uuid.uuid4().hex[:8]}",
        description="reportable ethanol",
        active=False,
        created_by=test_admin_user.id,
        modified_by=test_admin_user.id,
    )
    db_session.add_all([lead, ethanol])
    db_session.flush()
    db_session.add_all(
        [
            AnalyteAlias(
                analyte_id=lead.id,
                alias=LEAD_SYNONYM,
                created_by=test_admin_user.id,
            ),
            AnalyteAlias(
                analyte_id=ethanol.id,
                alias=ETHANOL_SYNONYM,
                created_by=test_admin_user.id,
            ),
        ]
    )
    db_session.commit()
    return {
        "lead_id": lead.id,
        "ethanol_id": ethanol.id,
        "lead_name": lead.name,
    }


@pytest.fixture
def portal_token(db_session: Session, test_admin_user) -> str:
    user = _make_user(
        db_session,
        role_name="Client",
        permissions=CLIENT_ROLE_PERMISSIONS,
        label="portal",
    )
    db_session.commit()
    return _token(user, db_session)


@pytest.fixture
def forged_portal_token(db_session: Session, test_admin_user) -> str:
    user = _make_user(
        db_session,
        role_name="Client",
        permissions=CLIENT_ROLE_PERMISSIONS,
        label="forged",
    )
    db_session.commit()
    return _token(user, db_session, permissions=FORGED_LAB_PERMISSIONS)


@pytest.fixture
def unsigned_token(db_session: Session, test_admin_user) -> str:
    user = _make_user(
        db_session,
        role_name="UnsignedReader",
        permissions=(),
        label="unsigned",
    )
    db_session.commit()
    return _token(user, db_session)


def test_client_cannot_list_aliases_for_active_analyte(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    before = _stored_aliases(db_session)
    response = client.get(
        f"/analytes/{synonym_catalog['lead_id']}/aliases",
        headers=_bearer(portal_token),
    )
    _synonyms_absent(response)
    assert response.status_code in (403, 404)
    assert _stored_aliases(db_session) == before


def test_client_cannot_list_aliases_for_inactive_analyte(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    before = _stored_aliases(db_session)
    response = client.get(
        f"/analytes/{synonym_catalog['ethanol_id']}/aliases",
        headers=_bearer(portal_token),
    )
    _synonyms_absent(response)
    assert response.status_code in (403, 404)
    assert _stored_aliases(db_session) == before


def test_client_catalog_list_omits_synonyms(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    response = client.get("/analytes?page=1&size=100", headers=_bearer(portal_token))
    _synonyms_absent(response)
    if response.status_code == 200:
        for row in response.json().get("analytes", []):
            assert row.get("aliases") in (None, [])


def test_client_inactive_filter_omits_synonyms(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    response = client.get(
        "/analytes?page=1&size=100&active=false",
        headers=_bearer(portal_token),
    )
    _synonyms_absent(response)
    if response.status_code == 200:
        for row in response.json().get("analytes", []):
            assert row.get("aliases") in (None, [])


def test_client_analyte_detail_omits_synonyms(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    response = client.get(
        f"/analytes/{synonym_catalog['lead_id']}",
        headers=_bearer(portal_token),
    )
    _synonyms_absent(response)
    if response.status_code == 200:
        assert response.json().get("aliases") in (None, [])
        assert response.json().get("id") == str(synonym_catalog["lead_id"])


def test_client_inactive_analyte_detail_omits_synonyms(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    response = client.get(
        f"/analytes/{synonym_catalog['ethanol_id']}",
        headers=_bearer(portal_token),
    )
    _synonyms_absent(response)
    if response.status_code == 200:
        assert response.json().get("aliases") in (None, [])
        assert response.json().get("id") == str(synonym_catalog["ethanol_id"])


def test_client_search_by_analyte_name_omits_synonyms(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    response = client.get(
        "/analytes",
        params={"search": synonym_catalog["lead_name"], "page": 1, "size": 100},
        headers=_bearer(portal_token),
    )
    _synonyms_absent(response)
    if response.status_code == 200:
        for row in response.json().get("analytes", []):
            assert row.get("aliases") in (None, [])


def test_forged_permission_claim_cannot_read_aliases(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    forged_portal_token: str,
):
    """The token claims laboratory permissions the Client role row does not have."""
    before = _stored_aliases(db_session)
    lead_id = synonym_catalog["lead_id"]
    paths = [
        f"/analytes/{lead_id}/aliases",
        f"/analytes/{synonym_catalog['ethanol_id']}/aliases",
        f"/analytes/{lead_id}",
        "/analytes?page=1&size=100",
        "/analytes?page=1&size=100&active=false",
    ]
    for path in paths:
        response = client.get(path, headers=_bearer(forged_portal_token))
        _synonyms_absent(response)
        if path.endswith("/aliases"):
            assert response.status_code in (403, 404)
    assert _stored_aliases(db_session) == before


def test_signed_in_user_without_permissions_cannot_read_aliases(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    unsigned_token: str,
):
    before = _stored_aliases(db_session)
    response = client.get(
        f"/analytes/{synonym_catalog['lead_id']}/aliases",
        headers=_bearer(unsigned_token),
    )
    _synonyms_absent(response)
    assert response.status_code in (403, 404)
    listed = client.get("/analytes?page=1&size=100", headers=_bearer(unsigned_token))
    _synonyms_absent(listed)
    detail = client.get(
        f"/analytes/{synonym_catalog['ethanol_id']}",
        headers=_bearer(unsigned_token),
    )
    _synonyms_absent(detail)
    assert _stored_aliases(db_session) == before


def test_anonymous_cannot_list_aliases(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
):
    before = _stored_aliases(db_session)
    response = client.get(f"/analytes/{synonym_catalog['lead_id']}/aliases")
    assert response.status_code == 401
    _synonyms_absent(response)
    assert _stored_aliases(db_session) == before


def test_config_edit_alias_read_returns_only_that_analyte(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    admin_token: str,
):
    response = client.get(
        f"/analytes/{synonym_catalog['lead_id']}/aliases",
        headers=_bearer(admin_token),
    )
    assert response.status_code == 200
    rows = response.json()
    assert {row["alias"] for row in rows} == {LEAD_SYNONYM}
    assert {row["analyte_id"] for row in rows} == {str(synonym_catalog["lead_id"])}
    other = client.get(
        f"/analytes/{synonym_catalog['ethanol_id']}/aliases",
        headers=_bearer(admin_token),
    )
    assert other.status_code == 200
    other_rows = other.json()
    assert {row["alias"] for row in other_rows} == {ETHANOL_SYNONYM}
    assert {row["analyte_id"] for row in other_rows} == {str(synonym_catalog["ethanol_id"])}


def test_config_edit_catalog_includes_synonyms(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    admin_token: str,
):
    listed = client.get(
        "/analytes?page=1&size=100&active=false",
        headers=_bearer(admin_token),
    )
    assert listed.status_code == 200
    by_id = {row["id"]: row for row in listed.json()["analytes"]}
    assert ETHANOL_SYNONYM in by_id[str(synonym_catalog["ethanol_id"])]["aliases"]
    assert LEAD_SYNONYM not in by_id[str(synonym_catalog["ethanol_id"])]["aliases"]

    detail = client.get(
        f"/analytes/{synonym_catalog['lead_id']}",
        headers=_bearer(admin_token),
    )
    assert detail.status_code == 200
    body = detail.json()
    assert body["id"] == str(synonym_catalog["lead_id"])
    assert body["aliases"] == [LEAD_SYNONYM]


def test_client_cannot_add_or_delete_alias(
    client: TestClient,
    db_session: Session,
    test_admin_user,
    synonym_catalog,
    portal_token: str,
):
    before = _stored_aliases(db_session)
    created = client.post(
        f"/analytes/{synonym_catalog['lead_id']}/aliases",
        headers=_bearer(portal_token),
        json={"alias": NEW_SYNONYM},
    )
    assert created.status_code == 403
    assert _stored_aliases(db_session) == before

    alias_id = (
        db_session.query(AnalyteAlias.id)
        .filter(AnalyteAlias.alias == LEAD_SYNONYM)
        .scalar()
    )
    deleted = client.delete(
        f"/analytes/{synonym_catalog['lead_id']}/aliases/{alias_id}",
        headers=_bearer(portal_token),
    )
    assert deleted.status_code == 403
    assert _stored_aliases(db_session) == before
