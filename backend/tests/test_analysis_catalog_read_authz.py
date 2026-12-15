"""Client portal reads must not return the lab assay price catalog.

GET /analyses and GET /analyses/{id} return price, method, turnaround, shelf
life, description, and custom attributes. The handlers only require a signed-in
user. The Client role holds sample, test, result, project, and batch read, and
does not hold config:edit, test:configure, or analysis:manage. These tests call
those routes, the inactive filter, and the battery routes that embed the assay
method. They fail while a portal account receives the commercial values.

A caller with config:edit still receives the commercial fields, and only for
the analysis id in the path. The check must read permissions from the role
stored for that user. A JWT that claims config:edit for a Client role must
still be refused. Refusing the read must leave the assay rows in place.

Not covered: GET /analyses/{id}/analytes returns linked analyte names and does
not return price, method, turnaround, shelf life, or custom attributes.
GET /analyses/{id}/analyte-rules and GET /analyses/{id}/param-defs already
require a configuration permission. Analysis create, update, and delete
already require config:edit, test:configure, or analysis:manage.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import create_access_token, get_password_hash, get_user_permissions
from models.analysis import Analysis
from models.client import Client
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant

# Obvious placeholder. Not a product credential.
_PLACEHOLDER_PASSWORD = "placeholder-password"

# Permissions migration 0136 leaves on the Client role.
_CLIENT_READ = (
    "sample:read",
    "test:read",
    "result:read",
    "project:read",
    "batch:read",
)

_FORGED_LAB_PERMISSIONS = [
    "config:edit",
    "test:configure",
    "analysis:manage",
]

_ACTIVE_COST = Decimal("9142.37")
_RETIRED_COST = Decimal("7605.19")


def _marker(kind: str, tag: str) -> str:
    return f"{kind}-{tag}"


def _grant_role(session: Session, role: Role, names: tuple[str, ...] | list[str]) -> None:
    perms = [
        _get_or_create(session, Permission, name, f"Permission: {name}")
        for name in names
    ]
    _grant(session, role, perms)


def _user(
    session: Session,
    org: Client,
    role_name: str,
    username: str,
    permissions: tuple[str, ...] | list[str],
) -> User:
    role = _get_or_create(session, Role, role_name, f"{role_name} role")
    _grant_role(session, role, permissions)
    user = User(
        name=username,
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(_PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
        active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post(
        "/auth/login",
        json={"username": username, "password": _PLACEHOLDER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _token(user: User, session: Session, permissions: list[str]) -> dict[str, str]:
    role_name = user.role.name if user.role is not None else (
        session.query(Role).filter(Role.id == user.role_id).one().name
    )
    encoded = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": permissions,
            "pwd_epoch": int(getattr(user, "password_epoch", 0) or 0),
        }
    )
    return {"Authorization": f"Bearer {encoded}"}


def _catalog(session: Session, owner: User) -> dict:
    """One active assay and one retired assay, plus a battery that names the method."""
    tag = uuid.uuid4().hex
    active_method = _marker("METHOD-ACTIVE", tag)
    retired_method = _marker("METHOD-RETIRED", tag)
    active_note = _marker("NOTE-ACTIVE", tag)
    retired_note = _marker("NOTE-RETIRED", tag)
    active_desc = _marker("DESC-ACTIVE", tag)
    retired_desc = _marker("DESC-RETIRED", tag)
    active = Analysis(
        name=f"Active assay {tag}",
        description=active_desc,
        method=active_method,
        turnaround_time=47,
        cost=_ACTIVE_COST,
        shelf_life=93,
        custom_attributes={"pricing_note": active_note},
        active=True,
        created_by=owner.id,
        modified_by=owner.id,
    )
    retired = Analysis(
        name=f"Retired assay {tag}",
        description=retired_desc,
        method=retired_method,
        turnaround_time=61,
        cost=_RETIRED_COST,
        shelf_life=128,
        custom_attributes={"pricing_note": retired_note},
        active=False,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add_all([active, retired])
    session.flush()
    from models.test_battery import BatteryAnalysis, TestBattery

    battery = TestBattery(
        name=f"Panel {tag}",
        description=f"Panel {tag}",
        active=True,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(battery)
    session.flush()
    session.add(
        BatteryAnalysis(
            battery_id=battery.id,
            analysis_id=active.id,
            sequence=1,
            optional=False,
        )
    )
    session.commit()
    return {
        "tag": tag,
        "active_id": active.id,
        "retired_id": retired.id,
        "battery_id": battery.id,
        "active_name": active.name,
        "retired_name": retired.name,
        "markers": (
            active_method,
            retired_method,
            active_note,
            retired_note,
            active_desc,
            retired_desc,
            str(_ACTIVE_COST),
            str(_RETIRED_COST),
        ),
        "active_method": active_method,
        "retired_method": retired_method,
        "active_note": active_note,
        "retired_note": retired_note,
    }


def _rows(payload) -> list[dict]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("analyses", "batteries"):
            nested = payload.get(key)
            if isinstance(nested, list):
                return [row for row in nested if isinstance(row, dict)]
        return [payload]
    return []


def _commercial_value(row: dict) -> bool:
    """True when a response object carries price, method, timing, or notes."""
    if row.get("cost") not in (None,):
        return True
    if row.get("method") not in (None, ""):
        return True
    if row.get("analysis_method") not in (None, ""):
        return True
    if row.get("turnaround_time") not in (None,):
        return True
    if row.get("shelf_life") not in (None,):
        return True
    description = row.get("description")
    if isinstance(description, str) and (
        description.startswith("DESC-ACTIVE-") or description.startswith("DESC-RETIRED-")
    ):
        return True
    attrs = row.get("custom_attributes")
    if isinstance(attrs, dict) and attrs:
        return True
    if isinstance(attrs, str) and attrs not in ("", "{}"):
        return True
    return False


def _portal_sees_catalog(response, markers: tuple[str, ...]) -> bool:
    """True when the portal caller received commercial assay data.

    403 and 404 are closed. 200 is closed only when the body has neither the
    stored commercial values nor price, method, timing, or note fields.
    Any other status is still open: a failure must not count as a refusal.
    """
    if any(marker in response.text for marker in markers):
        return True
    if response.status_code in (403, 404):
        return False
    if response.status_code != 200:
        return True
    payload = response.json()
    return any(_commercial_value(row) for row in _rows(payload))


def _portal_reads(client: TestClient, headers: dict[str, str], catalog: dict) -> dict:
    active_id = catalog["active_id"]
    retired_id = catalog["retired_id"]
    battery_id = catalog["battery_id"]
    return {
        "list": client.get("/analyses", params={"size": 500}, headers=headers),
        "list_inactive": client.get(
            "/analyses",
            params={"active": False, "size": 500},
            headers=headers,
        ),
        "list_by_name": client.get(
            "/analyses",
            params={"search": catalog["active_name"], "size": 500},
            headers=headers,
        ),
        "active": client.get(f"/analyses/{active_id}", headers=headers),
        "retired": client.get(f"/analyses/{retired_id}", headers=headers),
        "battery": client.get(f"/test-batteries/{battery_id}", headers=headers),
        "battery_analyses": client.get(
            f"/test-batteries/{battery_id}/analyses",
            headers=headers,
        ),
    }


def _assert_portal_closed(reads: dict, catalog: dict) -> None:
    leaked = {
        name: {"status": response.status_code, "body": response.text}
        for name, response in reads.items()
        if _portal_sees_catalog(response, catalog["markers"])
    }
    assert leaked == {}


def _stored_costs(session: Session, catalog: dict) -> dict[str, Decimal | None]:
    rows = (
        session.query(Analysis)
        .filter(Analysis.id.in_([catalog["active_id"], catalog["retired_id"]]))
        .all()
    )
    return {str(row.id): row.cost for row in rows}


def test_client_portal_login_reads_assay_prices_methods_and_notes(
    client: TestClient, db_session: Session
):
    """A Client signed in with the seeded read permissions lists every active
    assay, filters to inactive assays, and opens an inactive assay by id.
    """
    portal = Client(name=f"Portal org {uuid.uuid4().hex[:8]}")
    lab = Client(name=f"Lab org {uuid.uuid4().hex[:8]}")
    db_session.add_all([portal, lab])
    db_session.flush()
    editor = _user(
        db_session,
        lab,
        "Config Editor",
        f"editor-{uuid.uuid4().hex[:8]}",
        ["config:edit"],
    )
    catalog = _catalog(db_session, editor)
    before = _stored_costs(db_session, catalog)
    reader = _user(
        db_session,
        portal,
        "Client",
        f"client-{uuid.uuid4().hex[:8]}",
        _CLIENT_READ,
    )
    headers = _login(client, reader.username)
    _assert_portal_closed(_portal_reads(client, headers, catalog), catalog)
    assert _stored_costs(db_session, catalog) == before


def test_forged_config_claim_cannot_read_assay_catalog(
    client: TestClient, db_session: Session
):
    """The token claims laboratory permissions the Client role row does not have."""
    portal = Client(name=f"Portal org {uuid.uuid4().hex[:8]}")
    lab = Client(name=f"Lab org {uuid.uuid4().hex[:8]}")
    db_session.add_all([portal, lab])
    db_session.flush()
    editor = _user(
        db_session,
        lab,
        "Config Editor",
        f"editor-{uuid.uuid4().hex[:8]}",
        ["config:edit"],
    )
    catalog = _catalog(db_session, editor)
    reader = _user(
        db_session,
        portal,
        "Client",
        f"client-{uuid.uuid4().hex[:8]}",
        _CLIENT_READ,
    )
    stored = get_user_permissions(reader, db_session)
    assert "config:edit" not in stored
    headers = _token(reader, db_session, _FORGED_LAB_PERMISSIONS)
    _assert_portal_closed(_portal_reads(client, headers, catalog), catalog)


def test_signed_in_reader_without_lab_permission_cannot_read_assay_catalog(
    client: TestClient, db_session: Session
):
    """The same commercial fields stay closed for a non-Client account that can sign in."""
    org = Client(name=f"Reader org {uuid.uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    owner = _user(
        db_session,
        org,
        "Sample Reader",
        f"reader-{uuid.uuid4().hex[:8]}",
        ["sample:read"],
    )
    catalog = _catalog(db_session, owner)
    headers = _login(client, owner.username)
    _assert_portal_closed(_portal_reads(client, headers, catalog), catalog)


def test_anonymous_analysis_read_is_unauthorized(
    client: TestClient, db_session: Session
):
    org = Client(name=f"Lab org {uuid.uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    owner = _user(
        db_session,
        org,
        "Config Editor",
        f"editor-{uuid.uuid4().hex[:8]}",
        ["config:edit"],
    )
    catalog = _catalog(db_session, owner)
    listing = client.get("/analyses", params={"size": 500})
    detail = client.get(f"/analyses/{catalog['active_id']}")
    retired = client.get(f"/analyses/{catalog['retired_id']}")
    assert listing.status_code == 401
    assert detail.status_code == 401
    assert retired.status_code == 401
    for marker in catalog["markers"]:
        assert marker not in listing.text
        assert marker not in detail.text
        assert marker not in retired.text


def test_config_edit_reads_only_the_requested_assay(
    client: TestClient, db_session: Session
):
    """config:edit receives the commercial fields of the analysis named in the path."""
    org = Client(name=f"Lab org {uuid.uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    editor = _user(
        db_session,
        org,
        "Config Editor",
        f"editor-{uuid.uuid4().hex[:8]}",
        ["config:edit"],
    )
    catalog = _catalog(db_session, editor)
    headers = _login(client, editor.username)

    active = client.get(f"/analyses/{catalog['active_id']}", headers=headers)
    assert active.status_code == 200, active.text
    active_body = active.json()
    assert active_body["id"] == str(catalog["active_id"])
    assert active_body["method"] == catalog["active_method"]
    assert Decimal(str(active_body["cost"])) == _ACTIVE_COST
    assert active_body["custom_attributes"]["pricing_note"] == catalog["active_note"]
    assert catalog["retired_method"] not in active.text
    assert catalog["retired_note"] not in active.text
    assert str(_RETIRED_COST) not in active.text

    retired = client.get(f"/analyses/{catalog['retired_id']}", headers=headers)
    assert retired.status_code == 200, retired.text
    retired_body = retired.json()
    assert retired_body["id"] == str(catalog["retired_id"])
    assert retired_body["method"] == catalog["retired_method"]
    assert Decimal(str(retired_body["cost"])) == _RETIRED_COST
    assert retired_body["custom_attributes"]["pricing_note"] == catalog["retired_note"]
    assert catalog["active_method"] not in retired.text
    assert catalog["active_note"] not in retired.text
    assert str(_ACTIVE_COST) not in retired.text

    listed = client.get("/analyses", params={"size": 500}, headers=headers)
    assert listed.status_code == 200, listed.text
    listed_ids = {row["id"] for row in listed.json()["analyses"]}
    assert str(catalog["active_id"]) in listed_ids
    by_id = {row["id"]: row for row in listed.json()["analyses"]}
    visible = by_id[str(catalog["active_id"])]
    assert visible["method"] == catalog["active_method"]
    assert Decimal(str(visible["cost"])) == _ACTIVE_COST
