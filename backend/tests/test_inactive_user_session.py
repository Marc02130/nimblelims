"""Disabled accounts must lose API access immediately.

Login already rejects an inactive account. These tests cover the gap after
that: a token issued while the account was active, then the account is
disabled, then the same token is used again.

They fail while the gap is present. A fix has to do both of the following
before these tests pass:

- ``get_current_user`` returns 401 for an inactive user before it sets the
  request's row-level-security context. Checking a different user, or
  checking and then loading the user again and continuing, still fails.
- ``DELETE /users/{id}`` and ``PATCH /users/{id}`` with ``active: false``
  bump ``password_epoch``, so tokens issued before deactivation stay invalid
  even if the account is later marked active again. Issued token ids are not
  stored, so this is the same retirement a password change applies to every
  other session.

Call styles covered here:

- ``get_current_user`` via ``GET /auth/me`` and ``GET /lists``
- ``app.core.rbac.require_permission`` via ``GET /samples``
- ``app.core.security.require_permission`` via
  ``GET /v1/lims-runs/{id}/value-choices``
- bearer and cookie (``POST /auth/change-password`` must not change the hash)

The MCP service only forwards the same bearer token to these routes. It has
no separate session check, so it is not called again here.
"""
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import CSRF_COOKIE_NAME, CSRF_HEADER_NAME
from app.core.security import get_password_hash, verify_password
from models.client import Client
from models.user import Permission, Role, User, role_permissions

# Obvious placeholders. Not a credential from any environment or config file.
PLACEHOLDER_VICTIM = "Placeholder-not-a-secret-1"
PLACEHOLDER_ADMIN = "Placeholder-not-a-secret-2"
PLACEHOLDER_OTHER = "Placeholder-not-a-secret-3"
PLACEHOLDER_REPLACEMENT = "Placeholder-not-a-secret-4"


def _perm(db: Session, name: str) -> Permission:
    row = db.query(Permission).filter(Permission.name == name).one_or_none()
    if row is None:
        row = Permission(name=name, description=name)
        db.add(row)
        db.flush()
    return row


def _role(db: Session, name: str, perm_names: list[str]) -> Role:
    role = Role(name=name, description=name)
    db.add(role)
    db.flush()
    for perm_name in perm_names:
        perm = _perm(db, perm_name)
        db.execute(
            role_permissions.insert().values(role_id=role.id, permission_id=perm.id)
        )
    return role


def _user(db: Session, org: Client, role: Role, label: str, password: str) -> User:
    suffix = uuid4().hex[:8]
    user = User(
        name=f"{label}-{suffix}",
        username=f"{label}-{suffix}",
        email=f"{label}-{suffix}@example.com",
        password_hash=get_password_hash(password),
        role_id=role.id,
        client_id=org.id,
        active=True,
        must_change_password=False,
        password_epoch=0,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _login(client: TestClient, username: str, password: str) -> str:
    response = client.post(
        "/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _org(db: Session) -> Client:
    org = Client(name=f"Session Lab {uuid4().hex[:8]}")
    db.add(org)
    db.flush()
    return org


def _accounts(db: Session):
    org = _org(db)
    admin_role = _role(db, f"session-admin-{uuid4().hex[:8]}", ["user:manage", "config:edit"])
    victim_role = _role(
        db,
        f"session-tech-{uuid4().hex[:8]}",
        ["sample:read", "sample:create", "result:enter"],
    )
    admin = _user(db, org, admin_role, "session-admin", PLACEHOLDER_ADMIN)
    victim = _user(db, org, victim_role, "session-victim", PLACEHOLDER_VICTIM)
    other = _user(db, org, victim_role, "session-other", PLACEHOLDER_OTHER)
    return admin, victim, other


def _snapshot_cookies(client: TestClient) -> list:
    return [(key, value) for key, value in client.cookies.items()]


def _restore_cookies(client: TestClient, saved: list) -> None:
    client.cookies.clear()
    for key, value in saved:
        client.cookies.set(key, value)


def _csrf_headers(client: TestClient) -> dict:
    csrf = client.cookies.get(CSRF_COOKIE_NAME)
    assert csrf
    return {CSRF_HEADER_NAME: csrf}


def _assert_rejected(response) -> None:
    username = None
    content_type = response.headers.get("content-type", "")
    if content_type.startswith("application/json") and response.content:
        payload = response.json()
        if isinstance(payload, dict):
            username = payload.get("username")
    assert response.status_code == 401, username


def _assert_password_unchanged(db: Session, user: User, password: str, epoch: int) -> None:
    db.refresh(user)
    assert verify_password(password, user.password_hash) is True
    assert verify_password(PLACEHOLDER_REPLACEMENT, user.password_hash) is False
    assert int(user.password_epoch or 0) == epoch


def _rejected_calls_leave_password(client: TestClient, db: Session, user: User, headers: dict) -> None:
    """Authenticated reads and a password change must stop, with no write."""
    epoch = int(user.password_epoch or 0)
    me = client.get("/auth/me", headers=headers)
    lists = client.get("/lists", headers=headers)
    samples = client.get("/samples", headers=headers)
    choices = client.get(
        f"/v1/lims-runs/{uuid4()}/value-choices",
        headers=headers,
    )
    changed = client.post(
        "/auth/change-password",
        headers=headers,
        json={
            "current_password": PLACEHOLDER_VICTIM,
            "new_password": PLACEHOLDER_REPLACEMENT,
        },
    )
    _assert_rejected(me)
    _assert_rejected(lists)
    _assert_rejected(samples)
    _assert_rejected(choices)
    _assert_rejected(changed)
    _assert_password_unchanged(db, user, PLACEHOLDER_VICTIM, epoch)
    assert db.info.get("rls_user_id") != str(user.id)


def test_delete_user_retires_every_bearer_issued_before_deactivation(
    client: TestClient, db_session: Session
):
    admin, victim, other = _accounts(db_session)
    first = _login(client, victim.username, PLACEHOLDER_VICTIM)
    second = _login(client, victim.username, PLACEHOLDER_VICTIM)
    other_token = _login(client, other.username, PLACEHOLDER_OTHER)
    admin_token = _login(client, admin.username, PLACEHOLDER_ADMIN)
    epoch_before = int(victim.password_epoch or 0)

    assert client.get("/auth/me", headers=_bearer(first)).status_code == 200
    assert client.get("/samples", headers=_bearer(first)).status_code == 200
    assert client.get("/lists", headers=_bearer(first)).status_code == 200
    active_choices = client.get(
        f"/v1/lims-runs/{uuid4()}/value-choices",
        headers=_bearer(first),
    )
    assert active_choices.status_code == 403

    deleted = client.delete(f"/users/{victim.id}", headers=_bearer(admin_token))
    assert deleted.status_code == 204
    db_session.refresh(victim)
    assert victim.active is False

    _rejected_calls_leave_password(client, db_session, victim, _bearer(first))
    _assert_rejected(client.get("/auth/me", headers=_bearer(second)))
    assert int(victim.password_epoch or 0) == epoch_before + 1
    still_in = client.get("/auth/me", headers=_bearer(other_token))
    assert still_in.status_code == 200
    assert still_in.json()["id"] == str(other.id)
    assert still_in.json()["username"] == other.username

    login_again = client.post(
        "/auth/login",
        json={"username": victim.username, "password": PLACEHOLDER_VICTIM},
    )
    assert login_again.status_code == 401


def test_patch_active_false_retires_bearer_sessions(
    client: TestClient, db_session: Session
):
    admin, victim, other = _accounts(db_session)
    token = _login(client, victim.username, PLACEHOLDER_VICTIM)
    other_token = _login(client, other.username, PLACEHOLDER_OTHER)
    admin_token = _login(client, admin.username, PLACEHOLDER_ADMIN)
    epoch_before = int(victim.password_epoch or 0)

    updated = client.patch(
        f"/users/{victim.id}",
        headers=_bearer(admin_token),
        json={"active": False},
    )
    assert updated.status_code == 200
    assert updated.json()["active"] is False
    db_session.refresh(victim)
    assert victim.active is False

    _rejected_calls_leave_password(client, db_session, victim, _bearer(token))
    assert int(victim.password_epoch or 0) == epoch_before + 1
    still_in = client.get("/samples", headers=_bearer(other_token))
    assert still_in.status_code == 200


def test_cookie_session_cannot_read_or_change_password_after_delete(
    client: TestClient, db_session: Session
):
    admin, victim, _other = _accounts(db_session)
    client.cookies.clear()
    _login(client, victim.username, PLACEHOLDER_VICTIM)
    assert client.cookies.get(CSRF_COOKIE_NAME)
    victim_cookies = _snapshot_cookies(client)

    before = client.get("/auth/me")
    assert before.status_code == 200
    assert before.json()["id"] == str(victim.id)

    admin_token = _login(client, admin.username, PLACEHOLDER_ADMIN)
    epoch_before = int(victim.password_epoch or 0)
    deleted = client.delete(f"/users/{victim.id}", headers=_bearer(admin_token))
    assert deleted.status_code == 204
    db_session.refresh(victim)
    assert victim.active is False
    assert db_session.info.get("rls_user_id") == str(admin.id)

    _restore_cookies(client, victim_cookies)
    me = client.get("/auth/me")
    changed = client.post(
        "/auth/change-password",
        headers=_csrf_headers(client),
        json={
            "current_password": PLACEHOLDER_VICTIM,
            "new_password": PLACEHOLDER_REPLACEMENT,
        },
    )
    _assert_rejected(me)
    _assert_rejected(changed)
    _assert_password_unchanged(
        db_session, victim, PLACEHOLDER_VICTIM, epoch_before + 1
    )
    assert int(victim.password_epoch or 0) == epoch_before + 1
    assert db_session.info.get("rls_user_id") == str(admin.id)


def test_inactive_row_is_rejected_before_rls_context_when_epoch_still_matches(
    client: TestClient, db_session: Session
):
    """Deactivation that forgets password_epoch must still be refused.

    The user row is the one named by the token. A check against some other
    active user, or a second load that ignores ``active``, would let this
    token through or act as the wrong person.
    """
    _admin, victim, other = _accounts(db_session)
    token = _login(client, victim.username, PLACEHOLDER_VICTIM)
    other_token = _login(client, other.username, PLACEHOLDER_OTHER)
    assert db_session.info.get("rls_user_id") == str(other.id)

    victim.active = False
    db_session.commit()
    db_session.refresh(victim)
    assert victim.active is False
    assert int(victim.password_epoch or 0) == 0

    _rejected_calls_leave_password(client, db_session, victim, _bearer(token))
    assert db_session.info.get("rls_user_id") == str(other.id)

    still_in = client.get("/auth/me", headers=_bearer(other_token))
    assert still_in.status_code == 200
    assert still_in.json()["id"] == str(other.id)
    assert still_in.json()["username"] == other.username


def test_tokens_from_before_deactivation_stay_invalid_after_reactivation(
    client: TestClient, db_session: Session
):
    admin, victim, _other = _accounts(db_session)
    first = _login(client, victim.username, PLACEHOLDER_VICTIM)
    second = _login(client, victim.username, PLACEHOLDER_VICTIM)
    admin_token = _login(client, admin.username, PLACEHOLDER_ADMIN)

    deleted = client.delete(f"/users/{victim.id}", headers=_bearer(admin_token))
    assert deleted.status_code == 204
    db_session.refresh(victim)
    assert victim.active is False
    _assert_rejected(client.get("/auth/me", headers=_bearer(first)))
    _assert_rejected(client.get("/lists", headers=_bearer(second)))

    restored = client.patch(
        f"/users/{victim.id}",
        headers=_bearer(admin_token),
        json={"active": True},
    )
    assert restored.status_code == 200
    assert restored.json()["active"] is True
    db_session.refresh(victim)
    assert victim.active is True
    assert int(victim.password_epoch or 0) >= 1

    _assert_rejected(client.get("/auth/me", headers=_bearer(first)))
    _assert_rejected(client.get("/samples", headers=_bearer(second)))
    _assert_rejected(client.get("/lists", headers=_bearer(first)))

    fresh = _login(client, victim.username, PLACEHOLDER_VICTIM)
    me = client.get("/auth/me", headers=_bearer(fresh))
    assert me.status_code == 200
    assert me.json()["id"] == str(victim.id)
    _assert_rejected(client.get("/auth/me", headers=_bearer(first)))
    _assert_rejected(client.get("/auth/me", headers=_bearer(second)))
