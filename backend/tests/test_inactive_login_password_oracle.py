"""Inactive sign-in must not confirm that a password matched.

POST /auth/login is the only operation that reports a different failure after
the password check succeeds for an inactive account. These tests fail while
that difference is visible, including through the lockout counter, and pass
when unknown usernames, wrong passwords, and inactive accounts are refused
the same way.

MCP login is not covered. Its client maps every login 401 to one error and
does not forward the backend message. Password reset refuses an inactive
account before it checks the password, so it does not share this split.
"""
from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import get_password_hash
from app.services.login_throttle import _max_failures
from models.user import Role, User
from tests.conftest import _get_or_create

# Obvious placeholders. Not account secrets.
MATCHING_PLACEHOLDER = "PLACEHOLDER"
OTHER_PLACEHOLDER = "PLACEHOLDER-OTHER"


def _username() -> str:
    return f"oracle-{uuid.uuid4().hex[:12]}"


def _add_user(db: Session, org, username: str, *, active: bool) -> User:
    role = _get_or_create(db, Role, "test_role", "Test role for authentication")
    user = User(
        name=f"Oracle {username}",
        username=username,
        email=f"{username}@example.com",
        password_hash=get_password_hash(MATCHING_PLACEHOLDER),
        role_id=role.id,
        client_id=org.id,
        must_change_password=False,
        active=active,
    )
    db.add(user)
    db.commit()
    return user


def _post(client: TestClient, username: str, secret: str):
    client.cookies.clear()
    return client.post(
        "/auth/login",
        json={"username": username, "password": secret},
    )


def _cookie_names(response) -> list[str]:
    names = []
    for raw in response.headers.get_list("set-cookie"):
        names.append(raw.split("=", 1)[0].strip().lower())
    return sorted(names)


def _observed(response) -> tuple:
    """Caller-visible login result, without cookie values.

    ``retry_after_seconds`` is how long the lock lasts. It moves with the
    clock, so it is not part of the comparison. The status and the lock
    code still are.
    """
    body = response.json()
    detail = body.get("detail")
    if isinstance(detail, dict):
        body = {
            **body,
            "detail": {
                key: value
                for key, value in detail.items()
                if key != "retry_after_seconds"
            },
        }
    return (
        response.status_code,
        body,
        response.headers.get("www-authenticate"),
        _cookie_names(response),
    )


def test_inactive_login_matches_other_failures(
    client: TestClient, db_session: Session, test_org
):
    """A matching secret on an inactive account is the same refusal as a miss.

    The account is signed in while active first, so the stored hash is the
    one the matching placeholder verifies. Deactivating it must not leave a
    different status, body, challenge header, or auth cookie.
    """
    username = _username()
    user = _add_user(db_session, test_org, username, active=True)

    opened = _post(client, username, MATCHING_PLACEHOLDER)
    assert opened.status_code == 200
    assert opened.json().get("access_token")

    user.active = False
    db_session.commit()

    matched = _observed(_post(client, username, MATCHING_PLACEHOLDER))
    missed = _observed(_post(client, username, OTHER_PLACEHOLDER))
    unknown = _observed(_post(client, _username(), MATCHING_PLACEHOLDER))

    assert matched[0] == 401
    assert matched == missed == unknown


def test_inactive_login_locks_out_like_a_wrong_password(
    client: TestClient, db_session: Session, test_org
):
    """Repeated matches on an inactive account follow the wrong-password lockout.

    A fix that only rewrites the message still fails this test when the
    matching attempt skips the failure counter and never locks.
    """
    attempts = _max_failures() + 1
    wrong_name = _username()
    match_name = _username()
    _add_user(db_session, test_org, wrong_name, active=False)
    _add_user(db_session, test_org, match_name, active=False)

    wrong_results = [
        _observed(_post(client, wrong_name, OTHER_PLACEHOLDER))
        for _ in range(attempts)
    ]
    match_results = [
        _observed(_post(client, match_name, MATCHING_PLACEHOLDER))
        for _ in range(attempts)
    ]

    assert match_results == wrong_results
    assert any(status == 429 for status, _body, _header, _cookies in match_results)
