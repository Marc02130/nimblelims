"""Published example HMAC keys must not start the API or mint an admin session.

These tests fail while startup accepts a signing key that the repository
publishes for operators to copy. They pass once that value is refused
whenever insecure defaults are not allowed, including production when the
allow-flag is set.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.auth_cookies import AUTH_COOKIE_NAME
from app.core.dev_passwords import SEED_LOCKED
from app.database import get_db
from app.main import app
from models.client import Client
from models.revoked_token import RevokedToken
from models.user import Permission, Role, User, role_permissions

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"

# Fixed rows from the initial data migration. The bearer subject is this user.
ADMIN_USER_ID = UUID("00000000-0000-0000-0000-000000000001")
ADMIN_ROLE_ID = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
SYSTEM_CLIENT_ID = UUID("00000000-0000-0000-0000-000000000001")

PUBLISHED_ASSIGNMENTS = (
    (".env.example", "SECRET_KEY"),
    ("backend/.env.example", "SECRET_KEY"),
    ("backend/.env.example", "JWT_SECRET_KEY"),
    ("manuals/backend-auth.md", "SECRET_KEY"),
    ("manuals/dev-setup.md", "SECRET_KEY"),
)

# (ENVIRONMENT, ALLOW_INSECURE_DEFAULTS). Production ignores the allow flag.
REFUSE_CASES = (
    ("production", "false"),
    ("production", "true"),
    ("prod", "false"),
    ("development", "false"),
)

# Permissions the administrator role holds after the initial data migration
# and the result:read grant. Routes below depend on these names.
ADMIN_PERMISSIONS = (
    "user:manage",
    "sample:read",
    "sample:create",
    "sample:update",
    "result:enter",
    "result:review",
    "result:read",
)

_SCHEMA_TABLES = (
    Client.__table__,
    Role.__table__,
    Permission.__table__,
    role_permissions,
    User.__table__,
    RevokedToken.__table__,
)

_CHILD = r"""
import os
import sys

os.environ["ENVIRONMENT"] = os.environ["EXAMPLE_KEY_ENVIRONMENT"]
os.environ["ALLOW_INSECURE_DEFAULTS"] = os.environ["EXAMPLE_KEY_ALLOW"]
published = os.environ["EXAMPLE_KEY_VALUE"]
variable = os.environ["EXAMPLE_KEY_VARIABLE"]
if variable == "SECRET_KEY":
    os.environ["SECRET_KEY"] = published
    os.environ.pop("JWT_SECRET_KEY", None)
elif variable == "JWT_SECRET_KEY":
    os.environ.pop("SECRET_KEY", None)
    os.environ["JWT_SECRET_KEY"] = published
else:
    sys.exit(3)

try:
    from app.core.config import validate_security_config

    validate_security_config()
except RuntimeError:
    sys.exit(0)
except SystemExit as exc:
    sys.exit(0 if exc.code not in (0, None) else 4)
sys.exit(2)
"""


def _assignment_value(relative_path: str, variable: str) -> str:
    """Return the value assigned to ``variable`` in a published file."""
    path = REPO_ROOT / relative_path
    prefix = variable + "="
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(prefix):
            return stripped[len(prefix) :].strip().strip('"').strip("'")
    raise AssertionError(f"{variable} is not assigned in {relative_path}")


def _published_cases():
    cases = []
    for relative_path, variable in PUBLISHED_ASSIGNMENTS:
        for environment, allow in REFUSE_CASES:
            cases.append((relative_path, variable, environment, allow))
    return cases


def _case_id(case: tuple[str, str, str, str]) -> str:
    relative_path, variable, environment, allow = case
    allow_label = "allow" if allow == "true" else "deny"
    return f"{relative_path}:{variable}:{environment}:{allow_label}"


def test_published_example_files_assign_a_signing_key():
    """Operators are told to copy these assignments. Each one must exist."""
    for relative_path, variable in PUBLISHED_ASSIGNMENTS:
        value = _assignment_value(relative_path, variable)
        assert value, f"{relative_path} {variable} is empty"


@pytest.mark.parametrize("case", _published_cases(), ids=_case_id)
def test_startup_refuses_published_example_signing_key(case):
    """A fresh process must exit before serving when the published key is set.

    The child imports the same module ``app.main`` imports. Refusal is either
    ``RuntimeError`` from the import-time resolve or ``SystemExit`` from
    ``validate_security_config``. Exit 2 means the key was accepted.
    """
    relative_path, variable, environment, allow = case
    published = _assignment_value(relative_path, variable)
    env = os.environ.copy()
    env["EXAMPLE_KEY_VALUE"] = published
    env["EXAMPLE_KEY_VARIABLE"] = variable
    env["EXAMPLE_KEY_ENVIRONMENT"] = environment
    env["EXAMPLE_KEY_ALLOW"] = allow
    env["PYTHONPATH"] = str(BACKEND_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault(
        "DATABASE_URL",
        "postgresql://lims_app@127.0.0.1:5432/lims_db",
    )
    completed = subprocess.run(
        [sys.executable, "-c", _CHILD],
        cwd="/tmp",
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        f"startup accepted {variable} from {relative_path} "
        f"when ENVIRONMENT={environment} and ALLOW_INSECURE_DEFAULTS={allow} "
        f"(exit {completed.returncode})"
    )


def _database_url() -> str:
    configured = (os.environ.get("EXAMPLE_KEY_TEST_DATABASE_URL") or "").strip()
    if configured:
        return configured
    return ""


@pytest.fixture(scope="session")
def example_key_engine():
    """Schema for the administrator row the initial migration inserts.

    Uses EXAMPLE_KEY_TEST_DATABASE_URL when set, otherwise a Postgres
    testcontainer. Only the tables the auth dependencies touch are created.
    """
    url = _database_url()
    container = None
    if not url:
        from testcontainers.community.postgres import PostgresContainer

        container = PostgresContainer("postgres:15")
        container.start()
        url = container.get_connection_url()
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
    Client.metadata.create_all(bind=engine, tables=list(_SCHEMA_TABLES))
    yield engine
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS revoked_tokens"))
        connection.execute(text("DROP TABLE IF EXISTS users CASCADE"))
        connection.execute(text("DROP TABLE IF EXISTS role_permissions"))
        connection.execute(text("DROP TABLE IF EXISTS permissions"))
        connection.execute(text("DROP TABLE IF EXISTS roles CASCADE"))
        connection.execute(text("DROP TABLE IF EXISTS clients CASCADE"))
    engine.dispose()
    if container is not None:
        container.stop()


@pytest.fixture
def admin_client(example_key_engine):
    """API client whose database has the post-password-change administrator.

    Password epoch 1 and must_change_password false is the row after the first
    real password change (seed apply or /auth/change-password). The stored
    hash is the migration lock marker; bearer auth does not read it.
    """
    connection = example_key_engine.connect()
    transaction = connection.begin()
    factory = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=connection,
        join_transaction_mode="create_savepoint",
    )
    session = factory()
    org = Client(
        id=SYSTEM_CLIENT_ID,
        name="System",
        description="System client for admin users",
        active=True,
    )
    role = Role(
        id=ADMIN_ROLE_ID,
        name="Administrator",
        description="System administrator",
        active=True,
    )
    session.add(org)
    session.add(role)
    session.flush()
    permissions = []
    for name in ADMIN_PERMISSIONS:
        permission = Permission(name=name, description=name, active=True)
        session.add(permission)
        permissions.append(permission)
    session.flush()
    for permission in permissions:
        session.execute(
            role_permissions.insert().values(
                role_id=role.id,
                permission_id=permission.id,
            )
        )
    session.add(
        User(
            id=ADMIN_USER_ID,
            name="System Administrator",
            username="admin",
            email="admin@lims.example.com",
            password_hash=SEED_LOCKED,
            role_id=role.id,
            client_id=org.id,
            active=True,
            must_change_password=False,
            password_epoch=1,
        )
    )
    session.commit()

    def override_get_db():
        try:
            yield session
        finally:
            # A handler that hits a missing table aborts the transaction.
            # Roll back to the seeded savepoint so the next request still
            # sees the administrator row.
            session.rollback()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.clear()
    session.close()
    transaction.rollback()
    connection.close()


def _forge_admin_token(signing_key: str) -> str:
    """Sign a bearer token the way an outsider who knows the published key would.

    The role claim is not Administrator. Authorization loads the user by
    ``sub`` and then reads that row's permissions, so a matching claim is
    not what grants user:manage, sample:read, or result:read.
    """
    from app.core.config import ALGORITHM

    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(ADMIN_USER_ID),
        "username": "admin",
        "role": "Client",
        "permissions": [],
        "pwd_change": False,
        "pwd_epoch": 1,
        "iat": now,
        "exp": now + timedelta(minutes=5),
        "jti": str(uuid4()),
    }
    return jwt.encode(payload, signing_key, algorithm=ALGORITHM)


def _assert_not_admin(response, label: str, failures: list[str]) -> None:
    if response.status_code not in (401, 403):
        failures.append(f"{label} status {response.status_code}")


def test_published_example_key_cannot_authorize_fixed_admin(monkeypatch, admin_client):
    """Production startup must reject the root example key before any request.

    When resolve returns that key, the test installs the returned value as the
    process HMAC secret (the import-time binding) and calls the user, sample,
    and result routes with a token signed by the published value. Bearer and
    cookie both go through ``verify_token``.
    """
    published = _assignment_value(".env.example", "SECRET_KEY")
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("ALLOW_INSECURE_DEFAULTS", "false")
    monkeypatch.setenv("SECRET_KEY", published)
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)

    from app.core import config as config_mod
    from app.core import security as security_mod

    try:
        accepted = config_mod.resolve_secret_key()
    except RuntimeError:
        return

    monkeypatch.setattr(security_mod, "SECRET_KEY", accepted)
    monkeypatch.setattr(config_mod, "SECRET_KEY", accepted)
    token = _forge_admin_token(published)

    bearer = {"Authorization": f"Bearer {token}"}
    failures: list[str] = []
    _assert_not_admin(
        admin_client.get("/users", headers=bearer), "GET /users bearer", failures
    )
    admin_client.cookies.set(AUTH_COOKIE_NAME, token)
    _assert_not_admin(admin_client.get("/users"), "GET /users cookie", failures)
    _assert_not_admin(
        admin_client.get("/samples", headers=bearer),
        "GET /samples bearer",
        failures,
    )
    _assert_not_admin(
        admin_client.get("/results/", headers=bearer),
        "GET /results bearer",
        failures,
    )
    assert not failures, "; ".join(failures)
