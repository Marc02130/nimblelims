"""Client and other signed-in readers must not receive analysis analyte rules.

GET /analyses/{analysis_id}/analyte-rules returns acceptance limits, the
calculation string, significant figures, and the default value. Writers of
those columns require config:edit, test:configure, or analysis:manage.
A signed-in Client, including one whose sample is on the assay, is not
granted that configuration. These tests fail while that read is open.
"""
from datetime import date
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import get_password_hash
from models.analysis import Analysis, Analyte, AnalysisAnalyte
from models.client import Client
from models.list import List, ListEntry
from models.project import Project
from models.sample import Sample
from models.user import Permission, Role, User, role_permissions

# Obvious placeholder. Not a product credential.
_PLACEHOLDER_PASSWORD = "placeholder-password"

_SENSITIVE_KEYS = (
    "high_value",
    "low_value",
    "calculation",
    "significant_figures",
    "default_value",
)


def _grant(session: Session, role: Role, names: list[str]) -> None:
    for name in names:
        perm = session.query(Permission).filter(Permission.name == name).one_or_none()
        if perm is None:
            perm = Permission(name=name, description=name)
            session.add(perm)
            session.flush()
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
    org: Client,
    role_name: str,
    username: str,
    permissions: list[str],
) -> User:
    role = session.query(Role).filter(Role.name == role_name).one_or_none()
    if role is None:
        role = Role(name=role_name, description=role_name)
        session.add(role)
        session.flush()
    _grant(session, role, permissions)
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
    return user


def _login(client: TestClient, username: str) -> dict[str, str]:
    response = client.post(
        "/auth/login",
        json={"username": username, "password": _PLACEHOLDER_PASSWORD},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _entry(session: Session, list_row: List, label: str) -> ListEntry:
    entry = ListEntry(list_id=list_row.id, name=f"{label}-{uuid4().hex[:8]}")
    session.add(entry)
    session.flush()
    return entry


def _rules(session: Session, owner: User) -> dict[str, dict]:
    """Two assays. One is later ordered on the caller's sample; one is not."""
    suffix = uuid4().hex[:8]
    catalog: dict[str, dict] = {}
    for key, high, low, figures in (
        ("on_sample", Decimal("812.125"), Decimal("3.875"), 7),
        ("unrelated", Decimal("640.250"), Decimal("1.125"), 5),
    ):
        analysis = Analysis(
            name=f"Assay {key} {suffix}",
            description=f"Menu description {key}",
            method="internal",
            created_by=owner.id,
            modified_by=owner.id,
            active=True,
        )
        analyte = Analyte(
            name=f"Analyte {key} {suffix}",
            created_by=owner.id,
            modified_by=owner.id,
            active=True,
        )
        session.add_all([analysis, analyte])
        session.flush()
        calculation = f"formula-{key}-{suffix}"
        default_value = f"default-{key}-{suffix}"
        session.add(
            AnalysisAnalyte(
                analysis_id=analysis.id,
                analyte_id=analyte.id,
                data_type="numeric",
                high_value=high,
                low_value=low,
                significant_figures=figures,
                calculation=calculation,
                default_value=default_value,
                is_required=True,
            )
        )
        catalog[key] = {
            "analysis_id": analysis.id,
            "analyte_id": analyte.id,
            "high_value": high,
            "low_value": low,
            "significant_figures": figures,
            "calculation": calculation,
            "default_value": default_value,
        }
    session.commit()
    return catalog


def _order_on_client_sample(
    session: Session, org: Client, owner: User, analysis_id
) -> None:
    catalog = List(name=f"Rules status {uuid4().hex[:8]}")
    session.add(catalog)
    session.flush()
    status = _entry(session, catalog, "status")
    sample_type = _entry(session, catalog, "type")
    project = Project(
        name=f"Client project {uuid4().hex[:8]}",
        client_id=org.id,
        status=status.id,
        start_date=date.today(),
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(project)
    session.flush()
    sample = Sample(
        name=f"Client sample {uuid4().hex[:8]}",
        project_id=project.id,
        sample_type=sample_type.id,
        status=status.id,
        created_by=owner.id,
        modified_by=owner.id,
    )
    session.add(sample)
    session.flush()
    from models.test import Test as LabTest

    session.add(
        LabTest(
            name=f"Client test {uuid4().hex[:8]}",
            sample_id=sample.id,
            analysis_id=analysis_id,
            status=status.id,
            created_by=owner.id,
            modified_by=owner.id,
        )
    )
    session.commit()


def _discloses_sensitive_rules(response, catalog: dict[str, dict]) -> bool:
    """True when the body carries limits, a formula, figures, or a default."""
    markers = []
    for rule in catalog.values():
        markers.append(rule["calculation"])
        markers.append(rule["default_value"])
    if any(marker in response.text for marker in markers):
        return True
    if response.status_code != 200:
        return False
    payload = response.json()
    rows = payload if isinstance(payload, list) else [payload]
    for row in rows:
        if not isinstance(row, dict):
            continue
        for key in _SENSITIVE_KEYS:
            if row.get(key) is not None:
                return True
    return False


def test_client_reads_analyte_rules_for_every_assay(
    client: TestClient, db_session: Session
):
    """A Client signed in with the seeded read permissions collects analysis
    ids and receives rules for an assay on their sample and one that is not.
    """
    org = Client(name=f"Portal org {uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    reader = _user(
        db_session,
        org,
        "Client",
        f"client-{uuid4().hex[:8]}",
        ["sample:read", "test:read", "result:read", "project:read", "batch:read"],
    )
    catalog = _rules(db_session, reader)
    _order_on_client_sample(
        db_session, org, reader, catalog["on_sample"]["analysis_id"]
    )
    headers = _login(client, reader.username)

    listed = client.get("/analyses", params={"size": 500}, headers=headers)
    assert listed.status_code == 200, listed.text
    listed_ids = {row["id"] for row in listed.json()["analyses"]}
    assert str(catalog["on_sample"]["analysis_id"]) in listed_ids
    assert str(catalog["unrelated"]["analysis_id"]) in listed_ids
    for row in listed.json()["analyses"]:
        assert "calculation" not in row
        assert "high_value" not in row
        assert "default_value" not in row

    leaked = []
    for key in ("unrelated", "on_sample"):
        analysis_id = catalog[key]["analysis_id"]
        detail = client.get(f"/analyses/{analysis_id}", headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["id"] == str(analysis_id)
        assert "calculation" not in detail.json()
        assert "high_value" not in detail.json()

        rules = client.get(f"/analyses/{analysis_id}/analyte-rules", headers=headers)
        if _discloses_sensitive_rules(rules, catalog) or rules.status_code not in (
            200,
            403,
            404,
        ):
            leaked.append(f"{key} status={rules.status_code} body={rules.text}")

        analytes = client.get(f"/analyses/{analysis_id}/analytes", headers=headers)
        assert analytes.status_code == 200, analytes.text
        assert catalog[key]["calculation"] not in analytes.text
        assert catalog[key]["default_value"] not in analytes.text
    assert leaked == []


def test_signed_in_reader_without_config_permission_cannot_read_rules(
    client: TestClient, db_session: Session
):
    """The same read stays closed for a non-Client account that can sign in."""
    org = Client(name=f"Other org {uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    reader = _user(
        db_session,
        org,
        "Sample Reader",
        f"reader-{uuid4().hex[:8]}",
        ["sample:read"],
    )
    catalog = _rules(db_session, reader)
    headers = _login(client, reader.username)
    leaked = []
    for key in ("unrelated", "on_sample"):
        rules = client.get(
            f"/analyses/{catalog[key]['analysis_id']}/analyte-rules",
            headers=headers,
        )
        if _discloses_sensitive_rules(rules, catalog) or rules.status_code not in (
            200,
            403,
            404,
        ):
            leaked.append(f"{key} status={rules.status_code} body={rules.text}")
    assert leaked == []


def test_config_edit_returns_the_requested_analysis_rules(
    client: TestClient, db_session: Session
):
    """config:edit may read the rules, and only the analysis named in the path."""
    org = Client(name=f"Lab org {uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    editor = _user(
        db_session,
        org,
        "Config Editor",
        f"editor-{uuid4().hex[:8]}",
        ["config:edit"],
    )
    catalog = _rules(db_session, editor)
    headers = _login(client, editor.username)

    requested = catalog["on_sample"]
    other = catalog["unrelated"]
    rules = client.get(
        f"/analyses/{requested['analysis_id']}/analyte-rules",
        headers=headers,
    )
    assert rules.status_code == 200, rules.text
    body = rules.json()
    assert len(body) == 1
    row = body[0]
    assert row["analyte_id"] == str(requested["analyte_id"])
    assert row["calculation"] == requested["calculation"]
    assert row["default_value"] == requested["default_value"]
    assert row["significant_figures"] == requested["significant_figures"]
    assert Decimal(str(row["high_value"])) == requested["high_value"]
    assert Decimal(str(row["low_value"])) == requested["low_value"]
    assert other["calculation"] not in rules.text
    assert other["default_value"] not in rules.text

    swapped = client.get(
        f"/analyses/{other['analysis_id']}/analyte-rules",
        headers=headers,
    )
    assert swapped.status_code == 200, swapped.text
    assert swapped.json()[0]["calculation"] == other["calculation"]
    assert requested["calculation"] not in swapped.text
