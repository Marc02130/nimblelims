"""Spec for username-only login lockout.

``POST /auth/login`` counts failures by normalized username and then rejects
later attempts for that username, including a correct password from a different
source. These tests fail while that global lock exists and pass once failures
are limited per username and source address.

A source is the connection peer on the published API port, or the
``X-Real-IP`` and ``X-Forwarded-For`` values the frontend proxy sets when the
peer is the proxy. After the failure cap the attacking source stays rejected.
A different source presenting the correct password must be accepted, and that
success must not clear the attacking source. After the lock window expires, a
new run of failures from the attacking source must still leave the other
source able to sign in.

``password_reset`` confirmation only calls ``LoginThrottleService.record_success``.
It does not share this failure counter, so it is not asserted here. There is
no lockout alert and no administrator unlock endpoint; those are not asserted.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import LOGIN_MAX_FAILURES
from app.core.security import get_password_hash
from app.main import app
from models.client import Client
from models.login_throttle import LoginThrottle
from models.user import Role, User

# Obvious placeholders. Not a deployed credential.
PLACEHOLDER_PASSWORD = "PLACEHOLDER_PASSWORD"
PLACEHOLDER_WRONG = "PLACEHOLDER_WRONG"

SEEDED_USERNAME = "admin"
PROXY_PEER = ("10.0.0.8", 50000)
ATTACKER_IP = "203.0.113.10"
VICTIM_IP = "203.0.113.20"
OTHER_IP = "203.0.113.30"


class _FixedUrlPostgres:
    """Session stand-in so this module can run against a local Postgres URL."""

    def __init__(self, url: str) -> None:
        self._url = url

    def get_connection_url(self) -> str:
        return self._url


@pytest.fixture(scope="session")
def pg_container():
    """Use NIMBLE_TEST_DATABASE_URL when Docker is unavailable."""
    url = os.environ.get("NIMBLE_TEST_DATABASE_URL")
    if url:
        yield _FixedUrlPostgres(url)
        return
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("pgvector/pgvector:pg15") as postgres:
        yield postgres


def _open_source(mode: str, source_ip: str) -> TestClient:
    if mode == "peer":
        return TestClient(app, client=(source_ip, 50000))
    if mode == "forwarded":
        return TestClient(
            app,
            client=PROXY_PEER,
            headers={
                "X-Real-IP": source_ip,
                "X-Forwarded-For": source_ip,
            },
        )
    raise AssertionError(mode)


@contextmanager
def _pair(mode: str, left_ip: str, right_ip: str) -> Iterator[tuple[TestClient, TestClient]]:
    left = _open_source(mode, left_ip)
    right = _open_source(mode, right_ip)
    try:
        yield left, right
    finally:
        left.close()
        right.close()


def _login(api: TestClient, username: str, password: str):
    return api.post(
        "/auth/login",
        json={"username": username, "password": password},
    )


def _detail_code(response) -> str:
    detail = response.json()["detail"]
    assert isinstance(detail, dict)
    code = detail.get("code")
    assert isinstance(code, str) and code
    folded = username_key(detail.get("message", ""))
    assert folded == "" or "admin" not in folded
    return code


def username_key(value: str) -> str:
    return (value or "").strip().lower()


def _exhaust(api: TestClient, username: str):
    """Send the configured failure cap, then require the source to be slowed."""
    last = None
    for _ in range(LOGIN_MAX_FAILURES):
        last = _login(api, username, PLACEHOLDER_WRONG)
        assert last.status_code in (401, 429)
        assert username_key(username) not in last.text.lower()
    assert last is not None
    if last.status_code != 429:
        last = _login(api, username, PLACEHOLDER_WRONG)
    assert last.status_code == 429
    _detail_code(last)
    assert last.headers.get("retry-after")
    assert username_key(username) not in last.text.lower()
    return last


def _create_admin(db_session: Session, org: Client) -> User:
    role = Role(name=f"lockout-{uuid4().hex}", description="login lockout spec")
    db_session.add(role)
    db_session.flush()
    user = User(
        name="System Administrator",
        username=SEEDED_USERNAME,
        email=f"admin-{uuid4().hex}@example.com",
        password_hash=get_password_hash(PLACEHOLDER_PASSWORD),
        role_id=role.id,
        client_id=org.id,
        active=True,
        must_change_password=True,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _assert_other_source_still_signs_in(attacker: TestClient, victim: TestClient) -> None:
    blocked = _login(attacker, SEEDED_USERNAME, PLACEHOLDER_PASSWORD)
    assert blocked.status_code == 429
    _detail_code(blocked)

    allowed = _login(victim, SEEDED_USERNAME, PLACEHOLDER_PASSWORD)
    assert allowed.status_code == 200, allowed.status_code

    still_blocked = _login(attacker, SEEDED_USERNAME, PLACEHOLDER_PASSWORD)
    assert still_blocked.status_code == 429
    _detail_code(still_blocked)


@pytest.mark.parametrize("source_mode", ["peer", "forwarded"])
def test_other_source_signs_in_after_username_failures(
    source_mode: str,
    client: TestClient,
    db_session: Session,
    test_org: Client,
) -> None:
    """Failures from one source must not lock the seeded admin username for another."""
    _ = client
    _create_admin(db_session, test_org)
    with _pair(source_mode, ATTACKER_IP, VICTIM_IP) as (attacker, victim):
        known = _exhaust(attacker, SEEDED_USERNAME)
        stranger = _open_source(source_mode, OTHER_IP)
        try:
            unknown = _exhaust(stranger, "nobody-login")
        finally:
            stranger.close()
        assert known.status_code == unknown.status_code
        assert _detail_code(known) == _detail_code(unknown)
        _assert_other_source_still_signs_in(attacker, victim)


@pytest.mark.parametrize("source_mode", ["peer", "forwarded"])
def test_normalized_username_failures_do_not_lock_other_source(
    source_mode: str,
    client: TestClient,
    db_session: Session,
    test_org: Client,
) -> None:
    """Case and surrounding spaces share the username key and must stay per source."""
    _ = client
    _create_admin(db_session, test_org)
    with _pair(source_mode, ATTACKER_IP, VICTIM_IP) as (attacker, victim):
        _exhaust(attacker, " Admin ")
        _assert_other_source_still_signs_in(attacker, victim)


@pytest.mark.parametrize("source_mode", ["peer", "forwarded"])
def test_expired_lock_can_be_renewed_without_blocking_other_source(
    source_mode: str,
    client: TestClient,
    db_session: Session,
    test_org: Client,
) -> None:
    """A fresh failure window after expiry still must not block a different source."""
    _ = client
    _create_admin(db_session, test_org)
    with _pair(source_mode, ATTACKER_IP, VICTIM_IP) as (attacker, victim):
        _exhaust(attacker, SEEDED_USERNAME)
        row = (
            db_session.query(LoginThrottle)
            .filter(LoginThrottle.username_normalized == SEEDED_USERNAME)
            .one()
        )
        row.locked_until = datetime.now(timezone.utc) - timedelta(seconds=30)
        db_session.commit()
        # The expired row is cleared on the next attempt, so the window starts over.
        restarted = _login(attacker, SEEDED_USERNAME, PLACEHOLDER_WRONG)
        assert restarted.status_code == 401, restarted.status_code
        _exhaust(attacker, SEEDED_USERNAME)
        _assert_other_source_still_signs_in(attacker, victim)
