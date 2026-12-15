"""Voiding one reagent use must put that quantity back on the lot once.

A lab seat with experiment:manage can record a use and void it. That seat
cannot set quantity_remaining (catalog writes require config:edit). The void
is the only credit those seats have, and it has to match the material that
was actually received.

Two voids of the same use, in flight together, must not both add
quantity_used back. After every void of the uses drawn from a lot,
quantity_remaining plus the quantity on still-active uses equals
quantity_received. A later use larger than that remainder is refused.

``scripts/neutralize_dev_reagent_uses.py`` repeats a read-then-add on a lot,
but only an operator runs it against a database they already control. It is
not covered here.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.security import create_access_token
from app.database import _engine_kwargs
from app.routers import reagents as reagent_routes
from app.schemas.reagent import ReagentUseCreate, ReagentUseUpdate
from models.client import Client
from models.flexible_experiment import LimsRun
from models.reagent import Reagent, ReagentLot, ReagentUse
from models.user import Permission, Role, User
from tests.conftest import _get_or_create, _grant

RECEIVED = Decimal("100")
USED = Decimal("40")


@pytest.fixture
def pool(db_engine):
    """Committed rows and a pool of real Postgres sessions.

    The app engine bounds lock waits. This pool turns that bound off so a
    test can hold the lot row until both voids have read the use. The race
    those voids already have does not need the hold; the hold only makes
    the overlap certain.
    """
    os.environ["DB_LOCK_TIMEOUT_MS"] = "0"
    url = db_engine.url.render_as_string(hide_password=False)
    engine = create_engine(url, pool_size=5, max_overflow=10, **_engine_kwargs(url))
    Session = sessionmaker(bind=engine, autoflush=False)
    tag = uuid.uuid4().hex[:8]
    with Session() as s:
        org = Client(name=f"Void race {tag}")
        role = Role(name=f"Lab Technician {tag}", description="experiment seat")
        s.add_all([org, role])
        s.flush()
        user = User(
            name="Void race tech",
            username=f"voidrace{tag}",
            email=f"voidrace{tag}@example.test",
            password_hash="x",
            role_id=role.id,
            client_id=org.id,
            must_change_password=False,
        )
        s.add(user)
        s.flush()
        reagent = Reagent(
            name=f"Void race reagent {tag}",
            unit="uL",
            created_by=user.id,
            modified_by=user.id,
        )
        s.add(reagent)
        s.flush()
        lot = ReagentLot(
            reagent_id=reagent.id,
            lot_number=f"VR-{tag}",
            unit="uL",
            quantity_received=RECEIVED,
            quantity_remaining=RECEIVED,
            qc_status="released",
            released=True,
            active=True,
            created_by=user.id,
            modified_by=user.id,
        )
        other = ReagentLot(
            reagent_id=reagent.id,
            lot_number=f"VR-other-{tag}",
            unit="uL",
            quantity_received=Decimal("7"),
            quantity_remaining=Decimal("7"),
            qc_status="released",
            released=True,
            active=True,
            created_by=user.id,
            modified_by=user.id,
        )
        run = LimsRun(name=f"Void race run {tag}", created_by=user.id)
        s.add_all([lot, other, run])
        s.commit()
        ids = dict(
            user=user.id,
            lot=lot.id,
            other=other.id,
            run=run.id,
            reagent=reagent.id,
            role=role.id,
            org=org.id,
        )
    yield Session, engine, ids
    with engine.begin() as c:
        c.execute(text("DELETE FROM reagent_uses WHERE reagent_lot_id IN (:a, :b)"), {"a": ids["lot"], "b": ids["other"]})
        c.execute(text("DELETE FROM reagent_lots WHERE id IN (:a, :b)"), {"a": ids["lot"], "b": ids["other"]})
        c.execute(text("DELETE FROM lims_runs WHERE id = :i"), {"i": ids["run"]})
        c.execute(text("DELETE FROM reagents WHERE id = :i"), {"i": ids["reagent"]})
        c.execute(text("DELETE FROM users WHERE id = :i"), {"i": ids["user"]})
        c.execute(text("DELETE FROM roles WHERE id = :i"), {"i": ids["role"]})
        c.execute(text("DELETE FROM clients WHERE id = :i"), {"i": ids["org"]})
    engine.dispose()


def _record(Session, ids, lot_id, qty):
    with Session() as s:
        user = s.get(User, ids["user"])
        body = ReagentUseCreate(
            reagent_lot_id=lot_id,
            lims_run_id=ids["run"],
            quantity_used=qty,
        )
        saved = reagent_routes.record_reagent_use(body, current_user=user, db=s)
        return saved.id


def _void_once(Session, ids, use_id):
    with Session() as s:
        user = s.get(User, ids["user"])
        try:
            reagent_routes.update_reagent_use(
                use_id,
                ReagentUseUpdate(active=False),
                current_user=user,
                db=s,
            )
            return "voided"
        except HTTPException as exc:
            return exc.status_code


def _ungranted_locks(conn) -> int:
    """Row locks another transaction is waiting on. pg_stat_activity does not
    report these waits, so the count comes from pg_locks."""
    return conn.execute(text("SELECT count(*) FROM pg_locks WHERE NOT granted")).scalar()


def _overlap_voids(Session, engine, ids, use_id):
    """Run two voids of one use that both observe it still active.

    A transaction holds the lot row first. Each void reads the use, then
    blocks on that row when it adds the quantity back. The hold drops once
    both are waiting, so the overlap does not depend on scheduling.
    """
    started = threading.Barrier(2)
    with engine.connect() as hold:
        tx = hold.begin()
        hold.execute(
            text("SELECT id FROM reagent_lots WHERE id = :i FOR UPDATE"),
            {"i": ids["lot"]},
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(_void_after, Session, ids, use_id, started) for _ in range(2)
            ]
            deadline = time.monotonic() + 5
            waiting = 0
            while time.monotonic() < deadline:
                waiting = _ungranted_locks(hold)
                if waiting >= 2 or all(f.done() for f in futures):
                    break
                time.sleep(0.02)
            tx.commit()
            outcomes = [f.result(timeout=20) for f in futures]
    return outcomes, waiting


def _void_after(Session, ids, use_id, started):
    started.wait(timeout=15)
    return _void_once(Session, ids, use_id)


def _lot_remaining(Session, lot_id) -> Decimal | None:
    with Session() as s:
        value = s.get(ReagentLot, lot_id).quantity_remaining
        return None if value is None else Decimal(value)


def _use_active(Session, use_id) -> bool:
    with Session() as s:
        return s.get(ReagentUse, use_id).active is True


def test_parallel_voids_of_one_use_cannot_invent_quantity(pool):
    """Two overlapping voids credit the lot at most once.

    A later use for more than the amount received is refused, and that
    refusal does not draw the lot down. The other lot is left alone.
    """
    Session, engine, ids = pool
    use_id = _record(Session, ids, ids["lot"], USED)
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED - USED

    outcomes, waiting = _overlap_voids(Session, engine, ids, use_id)
    remaining = _lot_remaining(Session, ids["lot"])
    active = _use_active(Session, use_id)
    other = _lot_remaining(Session, ids["other"])

    oversize = _try_use(Session, ids, ids["lot"], RECEIVED + 1)
    after_refusal = _lot_remaining(Session, ids["lot"])

    assert active is False, outcomes
    assert other == Decimal("7")
    assert remaining == RECEIVED and oversize == 422 and after_refusal == RECEIVED, (
        f"voids {outcomes} (waiting locks {waiting}) left {remaining} "
        f"on a lot that received {RECEIVED}; a later use of {RECEIVED + 1} "
        f"was {oversize}, and remaining afterward was {after_refusal}"
    )

    within = _try_use(Session, ids, ids["lot"], Decimal("1"))
    assert within == "accepted"
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED - Decimal("1")


def test_second_void_of_the_same_use_does_not_credit_again(pool):
    Session, _engine, ids = pool
    use_id = _record(Session, ids, ids["lot"], USED)
    assert _void_once(Session, ids, use_id) == "voided"
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED
    _void_once(Session, ids, use_id)
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED
    assert _use_active(Session, use_id) is False


def test_parallel_voids_of_distinct_uses_each_credit_once(pool):
    """Two different uses voided together each return their own quantity."""
    Session, _engine, ids = pool
    first = _record(Session, ids, ids["lot"], Decimal("10"))
    second = _record(Session, ids, ids["lot"], Decimal("15"))
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED - Decimal("25")
    started = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool_exec:
        outcomes = list(
            pool_exec.map(
                lambda use_id: _void_after(Session, ids, use_id, started),
                (first, second),
            )
        )
    assert outcomes.count("voided") == 2, outcomes
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED
    assert _use_active(Session, first) is False
    assert _use_active(Session, second) is False


def test_note_edit_does_not_credit_the_lot(pool):
    Session, _engine, ids = pool
    use_id = _record(Session, ids, ids["lot"], USED)
    with Session() as s:
        user = s.get(User, ids["user"])
        reagent_routes.update_reagent_use(
            use_id,
            ReagentUseUpdate(note="corrected label"),
            current_user=user,
            db=s,
        )
    assert _lot_remaining(Session, ids["lot"]) == RECEIVED - USED
    assert _use_active(Session, use_id) is True


def test_void_of_untracked_lot_does_not_invent_a_remainder(pool):
    Session, _engine, ids = pool
    with Session() as s:
        lot = s.get(ReagentLot, ids["other"])
        lot.quantity_remaining = None
        lot.quantity_received = None
        s.commit()
    use_id = _record(Session, ids, ids["other"], Decimal("3"))
    assert _void_once(Session, ids, use_id) == "voided"
    assert _lot_remaining(Session, ids["other"]) is None
    assert _use_active(Session, use_id) is False


def _try_use(Session, ids, lot_id, qty):
    with Session() as s:
        user = s.get(User, ids["user"])
        try:
            reagent_routes.record_reagent_use(
                ReagentUseCreate(
                    reagent_lot_id=lot_id,
                    lims_run_id=ids["run"],
                    quantity_used=qty,
                ),
                current_user=user,
                db=s,
            )
            return "accepted"
        except HTTPException as exc:
            return exc.status_code


def _headers(user, role_name, permissions):
    token = create_access_token(
        {
            "sub": str(user.id),
            "username": user.username,
            "role": role_name,
            "permissions": permissions,
        }
    )
    return {"Authorization": f"Bearer {token}"}


def test_experiment_seat_voids_through_the_route_and_cannot_set_quantity(client, db_session, test_org):
    """The shipped PATCH /v1/reagent-uses/{id} is the void, and it is open to
    experiment:manage. The same seat is refused on PATCH quantity_remaining.
    """
    tech_role = _get_or_create(db_session, Role, "Lab Technician", "Laboratory technician")
    editor_role = _get_or_create(db_session, Role, "Configuration Editor", "Catalog editor")
    manage = _get_or_create(db_session, Permission, "experiment:manage", "Manage experiments")
    edit = _get_or_create(db_session, Permission, "config:edit", "Edit configuration")
    _grant(db_session, tech_role, [manage])
    _grant(db_session, editor_role, [edit])
    tag = uuid.uuid4().hex[:8]
    tech = User(
        name="Bench tech",
        username=f"bench{tag}",
        email=f"bench{tag}@example.test",
        password_hash="x",
        role_id=tech_role.id,
        client_id=test_org.id,
        must_change_password=False,
    )
    editor = User(
        name="Catalog editor",
        username=f"editor{tag}",
        email=f"editor{tag}@example.test",
        password_hash="x",
        role_id=editor_role.id,
        client_id=test_org.id,
        must_change_password=False,
    )
    db_session.add_all([tech, editor])
    db_session.commit()
    tech_h = _headers(tech, "Lab Technician", ["experiment:manage"])
    editor_h = _headers(editor, "Configuration Editor", ["config:edit"])

    reagent = client.post(
        "/v1/reagents",
        headers=editor_h,
        json={"name": f"Seat reagent {tag}", "unit": "uL"},
    )
    assert reagent.status_code == 201, reagent.text
    lot = client.post(
        "/v1/reagent-lots",
        headers=editor_h,
        json={
            "reagent_id": reagent.json()["id"],
            "lot_number": f"SEAT-{tag}",
            "quantity_received": "100",
            "qc_status": "released",
        },
    )
    assert lot.status_code == 201, lot.text
    lot_id = lot.json()["id"]
    run = LimsRun(name=f"Seat run {tag}", created_by=tech.id)
    db_session.add(run)
    db_session.commit()

    denied = client.post(
        "/v1/reagent-uses",
        headers=editor_h,
        json={"reagent_lot_id": lot_id, "lims_run_id": str(run.id), "quantity_used": "5"},
    )
    assert denied.status_code == 403

    recorded = client.post(
        "/v1/reagent-uses",
        headers=tech_h,
        json={"reagent_lot_id": lot_id, "lims_run_id": str(run.id), "quantity_used": "25"},
    )
    assert recorded.status_code == 201, recorded.text
    use_id = recorded.json()["id"]
    assert Decimal(client.get(f"/v1/reagent-lots/{lot_id}", headers=tech_h).json()["quantity_remaining"]) == Decimal("75")

    invented = client.patch(
        f"/v1/reagent-lots/{lot_id}",
        headers=tech_h,
        json={"quantity_remaining": "1000"},
    )
    assert invented.status_code == 403
    assert Decimal(client.get(f"/v1/reagent-lots/{lot_id}", headers=tech_h).json()["quantity_remaining"]) == Decimal("75")

    voided = client.patch(f"/v1/reagent-uses/{use_id}", headers=tech_h, json={"active": False})
    assert voided.status_code == 200, voided.text
    assert voided.json()["active"] is False
    assert Decimal(client.get(f"/v1/reagent-lots/{lot_id}", headers=tech_h).json()["quantity_remaining"]) == Decimal("100")

    second = client.patch(f"/v1/reagent-uses/{use_id}", headers=tech_h, json={"active": False})
    assert Decimal(client.get(f"/v1/reagent-lots/{lot_id}", headers=tech_h).json()["quantity_remaining"]) == Decimal("100")
    assert second.status_code != 201

    too_much = client.post(
        "/v1/reagent-uses",
        headers=tech_h,
        json={"reagent_lot_id": lot_id, "lims_run_id": str(run.id), "quantity_used": "101"},
    )
    assert too_much.status_code == 422
    assert Decimal(client.get(f"/v1/reagent-lots/{lot_id}", headers=tech_h).json()["quantity_remaining"]) == Decimal("100")
