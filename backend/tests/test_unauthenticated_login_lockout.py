"""Unauthenticated sign-in must not lock a laboratory account.

These tests are the spec for the lockout bug. They fail while a caller who has
not proved they know the password can keep a known username from signing in.
They pass when failed attempts no longer deny a later correct password from a
different source address, including after the lockout window and another wave
of failures.

The password strings below are obvious placeholders for the test user this
module creates. They are not deployed credentials.
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.config import LOGIN_LOCKOUT_MINUTES, LOGIN_MAX_FAILURES
from app.core.security import get_password_hash
from app.main import app
from models.user import Role, User

# Documentation ranges (TEST-NET-2 and TEST-NET-3). Two peers, neither is the other.
VICTIM_PEER = ("198.51.100.20", 50000)
ATTACKER_PEER = ("203.0.113.10", 50000)

PLACEHOLDER_PASSWORD = "placeholder-not-a-secret"
PLACEHOLDER_WRONG_PASSWORD = "placeholder-wrong-attempt"


def _peer(address: tuple[str, int]) -> TestClient:
    return TestClient(app, client=address)


def _staff_user(db_session, org, *, username: str, role_name: str) -> User:
    role = Role(name=role_name, description=role_name)
    db_session.add(role)
    db_session.flush()
    user = User(
        name=f"{username} person",
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=org.id,
        active=True,
        must_change_password=False,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _login(peer: TestClient, username: str, password: str):
    """POST /auth/login with no Authorization header and no session cookie."""
    peer.cookies.clear()
    return peer.post(
        "/auth/login",
        json={"username": username, "password": password},
    )


def _wrong_attempts(peer: TestClient, presented_username: str, count: int) -> None:
    for _ in range(count):
        _login(peer, presented_username, PLACEHOLDER_WRONG_PASSWORD)


def _assert_can_sign_in(peer: TestClient, username: str) -> None:
    response = _login(peer, username, PLACEHOLDER_PASSWORD)
    assert response.status_code == 200, response.status_code
    body = response.json()
    assert body["username"] == username
    token = body.get("access_token")
    assert isinstance(token, str) and token
    me = peer.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.status_code
    assert me.json()["username"] == username


def _use_app_database(client: TestClient) -> None:
    """The client fixture installs the test database on the shared app.

    Peers below are separate clients so each has its own source address.
    """
    if client.app is not app:
        raise RuntimeError("login tests must call the application under test")


def test_wrong_password_from_another_address_does_not_lock_admin(
    client, db_session, test_org
):
    """Existing user, wrong password: the found-user failure branch."""
    _use_app_database(client)
    _staff_user(db_session, test_org, username="admin", role_name="Administrator")
    victim = _peer(VICTIM_PEER)
    attacker = _peer(ATTACKER_PEER)

    _assert_can_sign_in(victim, "admin")
    _wrong_attempts(attacker, "admin", LOGIN_MAX_FAILURES)
    _assert_can_sign_in(victim, "admin")


def test_wrong_password_from_another_address_does_not_lock_lab_tech(
    client, db_session, test_org
):
    """Same failure branch for a non-administrator username the lab publishes."""
    _use_app_database(client)
    _staff_user(db_session, test_org, username="lab-tech", role_name="Lab Technician")
    victim = _peer(VICTIM_PEER)
    attacker = _peer(ATTACKER_PEER)

    _assert_can_sign_in(victim, "lab-tech")
    _wrong_attempts(attacker, "lab-tech", LOGIN_MAX_FAILURES)
    _assert_can_sign_in(victim, "lab-tech")


@pytest.mark.parametrize(
    "presented",
    [
        "Admin",
        " admin",
        "admin ",
    ],
)
def test_unmatched_username_that_normalizes_to_the_account_does_not_lock(
    client, db_session, test_org, presented
):
    """User-not-found branch. The stored username is admin; these values are not equal to it.

    The throttle key is the stripped lowercase form, so they still select that account.
    """
    _use_app_database(client)
    _staff_user(db_session, test_org, username="admin", role_name="Administrator")
    victim = _peer(VICTIM_PEER)
    attacker = _peer(ATTACKER_PEER)

    _assert_can_sign_in(victim, "admin")
    _wrong_attempts(attacker, presented, LOGIN_MAX_FAILURES)
    _assert_can_sign_in(victim, "admin")


def test_failures_after_the_lockout_window_do_not_renew_the_lock(
    client, db_session, test_org, monkeypatch
):
    """After the lockout interval, another full wave of failures still leaves sign-in working.

    The clock stands in for waiting LOGIN_LOCKOUT_MINUTES. record_failure and
    check_allowed both read it, so expiry and the next wave run the real service.
    """
    _use_app_database(client)
    _staff_user(db_session, test_org, username="admin", role_name="Administrator")

    class _Clock:
        instant = datetime.now(timezone.utc)

        @classmethod
        def now(cls, tz=None):
            current = cls.instant
            if tz is None:
                return current.replace(tzinfo=None)
            return current.astimezone(tz)

    monkeypatch.setattr("app.services.login_throttle.datetime", _Clock)

    victim = _peer(VICTIM_PEER)
    attacker = _peer(ATTACKER_PEER)
    _assert_can_sign_in(victim, "admin")
    _wrong_attempts(attacker, "admin", LOGIN_MAX_FAILURES)
    _Clock.instant = _Clock.instant + timedelta(minutes=LOGIN_LOCKOUT_MINUTES, seconds=1)
    _wrong_attempts(attacker, "admin", LOGIN_MAX_FAILURES)
    _assert_can_sign_in(victim, "admin")
