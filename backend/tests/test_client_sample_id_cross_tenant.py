"""Cross-tenant client sample id on receipt and bulk accession.

A client-supplied sample id is stored on samples.client_sample_id. Receipt
and bulk accession look for an existing row with the caller's session, which
row-level security limits to projects that caller can access. The column is
also unique for the whole table. These tests run as lims_app (NOBYPASSRLS)
with the session user set, which is how POST /samples/receive and
POST /samples/bulk-accession run.

They fail while one organization's saved id can block another organization
that cannot see that row. A later lookup of the same id, between the visible
check and the insert, still fails these tests: the second receipt must
complete. Omitting the id, and storing an empty string, must be repeatable.
The same project must still refuse a second non-empty id.

Not covered, because those operations do not write samples.client_sample_id:
POST /samples (create_sample), POST /samples/accession, and PATCH
/samples/{id}. Entry write-back cannot target the column either
(SAMPLE_WRITE_BACK_COLUMNS).
"""
from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.orm import joinedload, sessionmaker

from app.core.lab_time import publish_lab_zone
from app.database import _apply_rls_gucs_on_begin
from app.core.security import set_current_user_id
from app.routers.samples import bulk_accession_samples
from app.schemas.sample import BulkSampleAccessioningRequest, BulkSampleUnique, SampleReceiveRequest
from app.services.atomic_receive_service import receive_sample
from models.lab_setting import LAB_SETTINGS_ID
from models.sample import Sample
from models.user import User

PASSWORD_PLACEHOLDER = "placeholder-not-a-credential"
RECEIVED = datetime(2026, 1, 2, 0, 0, 0)
DUE = datetime(2026, 12, 31, 0, 0, 0)

# ensure_lims_app_role grants every public table to lims_app at process start.
# Alembic does not. These are the tables receipt and bulk accession touch.
RUNTIME_GRANTS = {
    "users": ("SELECT",),
    "roles": ("SELECT",),
    "clients": ("SELECT",),
    "projects": ("SELECT",),
    "project_users": ("SELECT",),
    "samples": ("SELECT", "INSERT", "UPDATE"),
    "containers": ("SELECT", "INSERT"),
    "contents": ("SELECT", "INSERT"),
    "container_types": ("SELECT",),
    "lists": ("SELECT",),
    "list_entries": ("SELECT",),
    "name_templates": ("SELECT",),
}


def _grant_runtime(conn) -> list:
    """Grant privileges the API role has after startup, and remember new ones."""
    added = []
    for table, privileges in RUNTIME_GRANTS.items():
        exists = _scalar(
            conn,
            """
            SELECT 1 FROM information_schema.tables
             WHERE table_schema = 'public' AND table_name = :table
            """,
            table=table,
        )
        if not exists:
            continue
        for privilege in privileges:
            already = conn.execute(
                text("SELECT has_table_privilege('lims_app', :table, :privilege)"),
                {"table": table, "privilege": privilege},
            ).scalar()
            if already:
                continue
            conn.execute(text(f"GRANT {privilege} ON TABLE {table} TO lims_app"))
            added.append((table, privilege))
    return added


def _revoke_runtime(conn, added: list) -> None:
    conn.execute(text("RESET ROLE"))
    for table, privilege in added:
        conn.execute(text(f"REVOKE {privilege} ON TABLE {table} FROM lims_app"))


def _scalar(conn, sql: str, **params):
    return conn.execute(text(sql), params).scalar()


def _require_permission(conn, role_name: str, permission: str) -> None:
    found = _scalar(
        conn,
        """
        SELECT 1
          FROM roles r
          JOIN role_permissions rp ON rp.role_id = r.id
          JOIN permissions p ON p.id = rp.permission_id
         WHERE r.name = :role AND p.name = :permission
        """,
        role=role_name,
        permission=permission,
    )
    assert found == 1, f"{role_name} is not granted {permission}"


def _actor_sessions(engine):
    """Same after-commit RLS hook the API session uses."""
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    event.listen(factory, "after_begin", _apply_rls_gucs_on_begin)
    return factory


class _Actor:
    """One lims_app session bound to a lab user. Re-applies role and RLS after commit."""

    def __init__(self, engine, user_id):
        self.user_id = str(user_id)
        self.db = _actor_sessions(engine)()
        self._bind()
        self.user = (
            self.db.query(User)
            .options(joinedload(User.role))
            .filter(User.id == user_id)
            .one()
        )

    def _bind(self) -> None:
        self.db.rollback()
        self.db.execute(text("RESET row_security"))
        self.db.execute(text("SET ROLE lims_app"))
        set_current_user_id(self.user_id, self.db)
        publish_lab_zone(self.db)

    def close(self) -> None:
        self.db.rollback()
        self.db.execute(text("RESET ROLE"))
        self.db.commit()
        self.db.close()


def _seed(conn, role_name: str) -> dict:
    _require_permission(conn, role_name, "sample:create")
    role_id = _scalar(conn, "SELECT id FROM roles WHERE name = :name", name=role_name)
    sample_type = _scalar(
        conn,
        """
        SELECT le.id FROM list_entries le
          JOIN lists l ON l.id = le.list_id
         WHERE le.name = 'Blood' AND l.name IN ('sample_types', 'Sample Types')
         LIMIT 1
        """,
    )
    matrix = _scalar(
        conn,
        """
        SELECT le.id FROM list_entries le
          JOIN lists l ON l.id = le.list_id
         WHERE l.name IN ('matrix_types', 'Matrix Types')
         ORDER BY le.name
         LIMIT 1
        """,
    )
    project_status = _scalar(
        conn,
        """
        SELECT le.id FROM list_entries le
          JOIN lists l ON l.id = le.list_id
         WHERE le.name = 'Active' AND l.name IN ('project_status', 'Project Status')
         LIMIT 1
        """,
    )
    assert sample_type and matrix and project_status and role_id

    suffix = uuid.uuid4().hex[:10]
    tube = uuid.uuid4()
    conn.execute(
        text(
            """
            INSERT INTO container_types (id, name, active, rows, columns)
            VALUES (:id, :name, true, 1, 1)
            """
        ),
        {"id": str(tube), "name": f"tube-{suffix}"},
    )
    orgs = []
    for label in ("alpha", "beta"):
        client_id = uuid.uuid4()
        user_id = uuid.uuid4()
        project_id = uuid.uuid4()
        conn.execute(
            text(
                """
                INSERT INTO clients (id, name, active, billing_info)
                VALUES (:id, :name, true, '{}')
                """
            ),
            {"id": str(client_id), "name": f"org-{label}-{suffix}"},
        )
        conn.execute(
            text(
                """
                INSERT INTO users (
                    id, name, username, email, password_hash, role_id, client_id,
                    active, must_change_password
                )
                VALUES (
                    :id, :name, :username, :email, :password_hash, :role_id, :client_id,
                    true, false
                )
                """
            ),
            {
                "id": str(user_id),
                "name": f"tech-{label}-{suffix}",
                "username": f"tech-{label}-{suffix}",
                "email": f"tech-{label}-{suffix}@example.test",
                "password_hash": PASSWORD_PLACEHOLDER,
                "role_id": str(role_id),
                "client_id": str(client_id),
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO projects (id, name, active, start_date, client_id, status)
                VALUES (:id, :name, true, DATE '2026-01-15', :client_id, :status)
                """
            ),
            {
                "id": str(project_id),
                "name": f"proj-{label}-{suffix}",
                "client_id": str(client_id),
                "status": str(project_status),
            },
        )
        conn.execute(
            text(
                """
                INSERT INTO project_users (project_id, user_id)
                VALUES (:project_id, :user_id)
                """
            ),
            {"project_id": str(project_id), "user_id": str(user_id)},
        )
        orgs.append(
            {
                "client_id": client_id,
                "user_id": user_id,
                "project_id": project_id,
            }
        )
    return {
        "suffix": suffix,
        "tube": tube,
        "sample_type": sample_type,
        "matrix": matrix,
        "alpha": orgs[0],
        "beta": orgs[1],
    }


def _cleanup(conn, world: dict) -> None:
    project_ids = [str(world["alpha"]["project_id"]), str(world["beta"]["project_id"])]
    user_ids = [str(world["alpha"]["user_id"]), str(world["beta"]["user_id"])]
    client_ids = [str(world["alpha"]["client_id"]), str(world["beta"]["client_id"])]
    conn.execute(text("RESET ROLE"))
    conn.execute(text("RESET row_security"))
    conn.execute(text("SET LOCAL row_security = off"))
    conn.execute(
        text(
            """
            DELETE FROM contents
             WHERE sample_id IN (SELECT id FROM samples WHERE project_id = ANY(CAST(:projects AS uuid[])))
            """
        ),
        {"projects": project_ids},
    )
    conn.execute(
        text(
            """
            DELETE FROM containers
             WHERE id IN (
                SELECT container_id FROM contents
                 WHERE sample_id IN (
                    SELECT id FROM samples WHERE project_id = ANY(CAST(:projects AS uuid[]))
                 )
             )
                OR created_by = ANY(CAST(:users AS uuid[]))
            """
        ),
        {"projects": project_ids, "users": user_ids},
    )
    conn.execute(
        text("DELETE FROM samples WHERE project_id = ANY(CAST(:projects AS uuid[]))"),
        {"projects": project_ids},
    )
    conn.execute(
        text("DELETE FROM project_users WHERE project_id = ANY(CAST(:projects AS uuid[]))"),
        {"projects": project_ids},
    )
    conn.execute(
        text("DELETE FROM projects WHERE id = ANY(CAST(:projects AS uuid[]))"),
        {"projects": project_ids},
    )
    conn.execute(
        text("DELETE FROM users WHERE id = ANY(CAST(:users AS uuid[]))"),
        {"users": user_ids},
    )
    conn.execute(
        text("DELETE FROM clients WHERE id = ANY(CAST(:clients AS uuid[]))"),
        {"clients": client_ids},
    )
    conn.execute(
        text("DELETE FROM container_types WHERE id = :tube"),
        {"tube": str(world["tube"])},
    )


@pytest.fixture
def tenants(migrated_engine):
    with migrated_engine.begin() as conn:
        conn.execute(
            text("UPDATE lab_settings SET timezone = 'UTC' WHERE id = :id"),
            {"id": str(LAB_SETTINGS_ID)},
        )
    # publish once so request models can validate dates before a session exists
    probe = sessionmaker(bind=migrated_engine)()
    try:
        publish_lab_zone(probe)
    finally:
        probe.close()

    def build(role_name: str):
        conn = migrated_engine.connect()
        trans = conn.begin()
        added = _grant_runtime(conn)
        world = _seed(conn, role_name)
        trans.commit()
        conn.close()
        world["grants"] = added
        actors = []

        def actor(which: str) -> _Actor:
            made = _Actor(migrated_engine, world[which]["user_id"])
            actors.append(made)
            return made

        def finish() -> None:
            for made in actors:
                made.close()
            with migrated_engine.begin() as cleanup:
                _cleanup(cleanup, world)
                _revoke_runtime(cleanup, world.get("grants") or [])

        world["actor"] = actor
        world["finish"] = finish
        return world

    yield build


def _receive(actor: _Actor, world: dict, org: dict, client_sample_id, barcode: str):
    body = SampleReceiveRequest(
        container_barcode=barcode,
        sample_type=world["sample_type"],
        project_id=org["project_id"],
        container_type_id=world["tube"],
        client_sample_id=client_sample_id,
    )
    try:
        return receive_sample(actor.db, body, actor.user)
    finally:
        actor._bind()


def _visible_ids(actor: _Actor, client_sample_id) -> list:
    rows = (
        actor.db.query(Sample.id)
        .filter(Sample.client_sample_id == client_sample_id, Sample.active == True)  # noqa: E712
        .all()
    )
    actor._bind()
    return [row[0] for row in rows]


def _stored_count(engine, client_sample_id) -> int:
    with engine.connect() as conn:
        conn.execute(text("RESET ROLE"))
        conn.execute(text("RESET row_security"))
        conn.execute(text("SET LOCAL row_security = off"))
        if client_sample_id is None:
            count = conn.execute(
                text("SELECT count(*) FROM samples WHERE client_sample_id IS NULL")
            ).scalar()
        else:
            count = conn.execute(
                text("SELECT count(*) FROM samples WHERE client_sample_id = :value"),
                {"value": client_sample_id},
            ).scalar()
        conn.commit()
    return int(count)


def _assert_second_receipt_completes(second_call, first_id, hidden_ids) -> None:
    """The second organization must save the id. Any refusal is the bug.

    hidden_ids is what that caller can already see. A conflict here confirms
    a row they cannot read. Repeating the lookup before insert still refuses
    and still fails this assertion.
    """
    assert first_id not in hidden_ids
    try:
        saved = second_call()
    except HTTPException as exc:
        pytest.fail(
            "second organization could not save this client sample id "
            f"({exc.status_code}: {exc.detail}). The caller cannot see the "
            "first sample, so the refusal confirms an id stored outside their "
            "row-level policy."
        )
    assert saved.sample_id != first_id
    return saved


@pytest.mark.parametrize("role_name", ["Lab Technician", "Lab Manager"])
def test_other_organization_can_receive_the_same_client_sample_id(tenants, migrated_engine, role_name):
    world = tenants(role_name)
    try:
        shared = f"CLIENT-{world['suffix']}"
        alpha = world["actor"]("alpha")
        beta = world["actor"]("beta")
        first = _receive(alpha, world, world["alpha"], shared, f"A-{world['suffix']}")
        hidden = _visible_ids(beta, shared)
        assert hidden == []
        second = _assert_second_receipt_completes(
            lambda: _receive(beta, world, world["beta"], shared, f"B-{world['suffix']}"),
            first.sample_id,
            hidden,
        )
        assert _visible_ids(beta, shared) == [second.sample_id]
        assert first.sample_id not in _visible_ids(beta, shared)
        assert _stored_count(migrated_engine, shared) == 2
    finally:
        world["finish"]()


def test_same_project_still_refuses_a_repeated_client_sample_id(tenants, migrated_engine):
    world = tenants("Lab Technician")
    try:
        shared = f"OWN-{world['suffix']}"
        alpha = world["actor"]("alpha")
        first = _receive(alpha, world, world["alpha"], shared, f"A1-{world['suffix']}")
        with pytest.raises(HTTPException) as raised:
            _receive(alpha, world, world["alpha"], shared, f"A2-{world['suffix']}")
        assert raised.value.status_code == 409
        assert first.sample_id in _visible_ids(alpha, shared)
        assert _visible_ids(alpha, shared) == [first.sample_id]
        assert _stored_count(migrated_engine, shared) == 1
    finally:
        world["finish"]()


def test_empty_client_sample_id_can_be_received_more_than_once(tenants, migrated_engine):
    world = tenants("Lab Technician")
    try:
        alpha = world["actor"]("alpha")
        beta = world["actor"]("beta")
        first = _receive(alpha, world, world["alpha"], "", f"E1-{world['suffix']}")
        second = _receive(alpha, world, world["alpha"], "", f"E2-{world['suffix']}")
        third = _receive(beta, world, world["beta"], "", f"E3-{world['suffix']}")
        assert len({first.sample_id, second.sample_id, third.sample_id}) == 3
        assert _stored_count(migrated_engine, "") == 3
    finally:
        world["finish"]()


def test_omitted_client_sample_id_can_be_received_more_than_once(tenants, migrated_engine):
    world = tenants("Lab Technician")
    before = _stored_count(migrated_engine, None)
    try:
        alpha = world["actor"]("alpha")
        beta = world["actor"]("beta")
        first = _receive(alpha, world, world["alpha"], None, f"N1-{world['suffix']}")
        second = _receive(beta, world, world["beta"], None, f"N2-{world['suffix']}")
        assert first.sample_id != second.sample_id
        assert _stored_count(migrated_engine, None) >= before + 2
    finally:
        world["finish"]()


def _bulk(actor: _Actor, world: dict, org: dict, client_sample_id: str, barcode: str, name: str):
    body = BulkSampleAccessioningRequest(
        due_date=DUE,
        received_date=RECEIVED,
        sample_type=world["sample_type"],
        matrix=world["matrix"],
        client_id=org["client_id"],
        project_id=org["project_id"],
        container_type_id=world["tube"],
        uniques=[
            BulkSampleUnique(
                name=name,
                client_sample_id=client_sample_id,
                container_name=barcode,
            )
        ],
    )
    try:
        return bulk_accession_samples(body, actor.user, actor.db)
    finally:
        actor._bind()


def test_other_organization_can_bulk_accession_the_same_client_sample_id(tenants, migrated_engine):
    world = tenants("Lab Technician")
    try:
        shared = f"BULK-{world['suffix']}"
        alpha = world["actor"]("alpha")
        beta = world["actor"]("beta")
        first_rows = _bulk(
            alpha, world, world["alpha"], shared, f"BA-{world['suffix']}", f"bn-a-{world['suffix']}"
        )
        first_id = first_rows[0].id
        hidden = _visible_ids(beta, shared)
        assert hidden == []
        second_rows = _assert_second_receipt_completes(
            lambda: _bulk(
                beta,
                world,
                world["beta"],
                shared,
                f"BB-{world['suffix']}",
                f"bn-b-{world['suffix']}",
            ),
            first_id,
            hidden,
        )
        assert second_rows[0].id != first_id
        assert _visible_ids(beta, shared) == [second_rows[0].id]
        assert _stored_count(migrated_engine, shared) == 2
    finally:
        world["finish"]()


def test_same_project_bulk_accession_still_refuses_a_repeated_client_sample_id(
    tenants, migrated_engine
):
    world = tenants("Lab Technician")
    try:
        shared = f"BULKOWN-{world['suffix']}"
        alpha = world["actor"]("alpha")
        _bulk(
            alpha, world, world["alpha"], shared, f"BO1-{world['suffix']}", f"bo1-{world['suffix']}"
        )
        with pytest.raises(HTTPException) as raised:
            _bulk(
                alpha,
                world,
                world["alpha"],
                shared,
                f"BO2-{world['suffix']}",
                f"bo2-{world['suffix']}",
            )
        assert raised.value.status_code in (400, 409)
        assert _stored_count(migrated_engine, shared) == 1
    finally:
        world["finish"]()


def test_empty_client_sample_id_can_be_bulk_accessioned_more_than_once(tenants, migrated_engine):
    world = tenants("Lab Technician")
    try:
        alpha = world["actor"]("alpha")
        beta = world["actor"]("beta")
        first = _bulk(
            alpha, world, world["alpha"], "", f"BE1-{world['suffix']}", f"be1-{world['suffix']}"
        )
        second = _bulk(
            alpha, world, world["alpha"], "", f"BE2-{world['suffix']}", f"be2-{world['suffix']}"
        )
        third = _bulk(
            beta, world, world["beta"], "", f"BE3-{world['suffix']}", f"be3-{world['suffix']}"
        )
        assert len({first[0].id, second[0].id, third[0].id}) == 3
        assert _stored_count(migrated_engine, "") == 3
    finally:
        world["finish"]()
