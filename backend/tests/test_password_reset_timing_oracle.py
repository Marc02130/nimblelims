"""Account enumeration by password-reset response time.

POST /auth/password-reset answers with one status and one body for every
address. The handler still opens SMTP, and waits on the server greeting,
only when the address belongs to one active user. These tests require that
wait to stay off the response: unknown, inactive, ambiguous, rate-limited,
and active addresses must finish in the same amount of time, on every
transport deliver_reset_email uses.

They fail while the greeting delay is still inside the request.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
import uuid

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("ALLOW_INSECURE_DEFAULTS", "true")
os.environ.setdefault("SECRET_KEY", "pytest-secret-key-not-for-production")
os.environ.setdefault(
    "DATABASE_URL",
    os.environ.get("PASSWORD_RESET_TIMING_DATABASE_URL")
    or "postgresql://lims_app@127.0.0.1:5432/lims_db",
)

import pytest
from fastapi import FastAPI
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core import config
from app.database import get_db
from app.routers.auth import router as auth_router
from app.services import password_reset as reset_service
from models.client import Client
from models.password_reset_token import PasswordResetToken
from models.user import Role, User

# Longer than a database lookup, shorter than the 20s SMTP timeout the
# client passes to smtplib. A real greeting wait of this length must not
# show up on the HTTP response.
BANNER_DELAY_SECONDS = 1.0
MAX_SPREAD_SECONDS = 0.4

_SCHEMA_READY = False


class _SlowGreetingServer:
    """TCP peer that accepts immediately and withholds the first bytes.

    smtplib.SMTP.connect reads the greeting in getreply before it returns
    from SMTP.__init__. smtplib.SMTP_SSL wraps the socket, which waits for
    the peer's handshake bytes, before that same read. Holding the first
    bytes for BANNER_DELAY_SECONDS is the wait the request must not include.
    """

    def __init__(self, delay_seconds: float) -> None:
        self.delay_seconds = delay_seconds
        self.accepted = 0
        self._closed = threading.Event()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closed.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2)

    def _accept_loop(self) -> None:
        while not self._closed.is_set():
            try:
                conn, _addr = self._sock.accept()
            except OSError:
                continue
            self.accepted += 1
            threading.Thread(target=self._speak, args=(conn,), daemon=True).start()

    def _speak(self, conn: socket.socket) -> None:
        try:
            time.sleep(self.delay_seconds)
            conn.sendall(b"220 timing.example ESMTP\r\n")
            conn.settimeout(5)
            buf = b""
            while not self._closed.is_set():
                try:
                    chunk = conn.recv(4096)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    cmd = line.strip().upper()
                    if cmd.startswith(b"DATA"):
                        conn.sendall(b"354 end with <CRLF>.<CRLF>\r\n")
                        while b"\r\n.\r\n" not in buf:
                            try:
                                more = conn.recv(4096)
                            except OSError:
                                return
                            if not more:
                                return
                            buf += more
                        buf = buf.split(b"\r\n.\r\n", 1)[1]
                        conn.sendall(b"250 queued\r\n")
                        continue
                    if cmd.startswith(b"QUIT"):
                        conn.sendall(b"221 bye\r\n")
                        return
                    conn.sendall(b"250 timing.example\r\n")
        except OSError:
            return
        finally:
            try:
                conn.close()
            except OSError:
                pass


def _prepare(engine) -> None:
    """Columns the reset lookup and token insert read and write.

    Audit foreign keys point at users, and users points back at roles and
    clients, so the ORM's CREATE TABLE cannot order them. The queries do not
    need those constraints; the column set matches the mapped tables.
    """
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with engine.begin() as conn:
        conn.execute(
            text(
                "DROP TABLE IF EXISTS password_reset_tokens, users, roles, clients CASCADE"
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE roles (
                    id UUID PRIMARY KEY,
                    name VARCHAR(255) NOT NULL UNIQUE,
                    description VARCHAR,
                    active BOOLEAN,
                    created_at TIMESTAMPTZ,
                    created_by UUID,
                    modified_at TIMESTAMPTZ,
                    modified_by UUID
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE clients (
                    id UUID PRIMARY KEY,
                    name VARCHAR(255) NOT NULL UNIQUE,
                    description VARCHAR,
                    active BOOLEAN,
                    created_at TIMESTAMPTZ,
                    created_by UUID,
                    modified_at TIMESTAMPTZ,
                    modified_by UUID,
                    abbreviation VARCHAR(50),
                    billing_info JSONB
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE users (
                    id UUID PRIMARY KEY,
                    name VARCHAR(255) NOT NULL UNIQUE,
                    description VARCHAR,
                    active BOOLEAN,
                    created_at TIMESTAMPTZ,
                    created_by UUID,
                    modified_at TIMESTAMPTZ,
                    modified_by UUID,
                    username VARCHAR(255) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    email VARCHAR(255) NOT NULL UNIQUE,
                    role_id UUID NOT NULL,
                    client_id UUID NOT NULL,
                    last_login TIMESTAMPTZ,
                    must_change_password BOOLEAN NOT NULL DEFAULT false,
                    password_epoch INTEGER NOT NULL DEFAULT 0
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE password_reset_tokens (
                    id UUID PRIMARY KEY,
                    user_id UUID NOT NULL,
                    token_hash VARCHAR(64) NOT NULL UNIQUE,
                    expires_at TIMESTAMPTZ NOT NULL,
                    used_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
        )
    _SCHEMA_READY = True


@pytest.fixture(scope="module")
def timing_engine():
    url = (os.environ.get("PASSWORD_RESET_TIMING_DATABASE_URL") or "").strip()
    if url:
        engine = create_engine(url)
        _prepare(engine)
        yield engine
        engine.dispose()
        return

    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:16") as pg:
        engine = create_engine(pg.get_connection_url())
        _prepare(engine)
        yield engine
        engine.dispose()


@pytest.fixture
def timing_app(timing_engine):
    session = sessionmaker(bind=timing_engine)()
    with timing_engine.begin() as conn:
        conn.execute(
            text("TRUNCATE password_reset_tokens, users, roles, clients CASCADE")
        )

    app = FastAPI()
    app.include_router(auth_router, prefix="/auth")

    def override_get_db():
        yield session

    app.dependency_overrides[get_db] = override_get_db
    yield app, session
    session.close()


def _add_user(session, email: str, *, active: bool) -> User:
    suffix = uuid.uuid4().hex[:12]
    role = Role(name=f"role-{suffix}", description="timing", active=True)
    org = Client(name=f"org-{suffix}", description="timing", active=True)
    session.add(role)
    session.add(org)
    session.flush()
    user = User(
        name=f"user-{suffix}",
        description="timing",
        username=f"user-{suffix}",
        email=email,
        password_hash="placeholder-hash-not-a-secret",
        role_id=role.id,
        client_id=org.id,
        active=active,
        must_change_password=False,
    )
    session.add(user)
    session.commit()
    return user


class _Reply:
    def __init__(self, status_code: int, body: object) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> object:
        return self._body


def _post(app: FastAPI, email: str) -> tuple[float, _Reply]:
    """Time until the response body is sent, not until later mail work ends.

    Starlette runs response background tasks only after the body message
    (starlette/responses.py). A client already has the bytes by then.
    Starlette's TestClient waits for the whole ASGI call, including that
    later work, so it is not the clock an attacker can measure.
    """
    payload = json.dumps({"email": email}).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/auth/password-reset",
        "raw_path": b"/auth/password-reset",
        "query_string": b"",
        "headers": [
            (b"host", b"testserver"),
            (b"accept", b"application/json"),
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode()),
        ],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }

    async def call() -> tuple[float, _Reply]:
        started = time.perf_counter()
        body_sent = asyncio.Event()
        state: dict[str, object] = {"status": None, "chunks": []}

        async def receive() -> dict:
            if not state.get("requested"):
                state["requested"] = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await body_sent.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            if message["type"] == "http.response.start":
                state["status"] = message["status"]
            elif message["type"] == "http.response.body":
                chunks = state["chunks"]
                assert isinstance(chunks, list)
                chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    state["elapsed"] = time.perf_counter() - started
                    body_sent.set()

        task = asyncio.create_task(app(scope, receive, send))
        try:
            await asyncio.wait_for(body_sent.wait(), timeout=BANNER_DELAY_SECONDS + 15)
        except asyncio.TimeoutError as exc:
            task.cancel()
            raise AssertionError("password-reset produced no response body") from exc
        elapsed = float(state["elapsed"])
        if not task.done():
            task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            if state["status"] is None:
                raise
        raw = b"".join(state["chunks"])
        parsed = json.loads(raw.decode()) if raw else None
        status = state["status"]
        assert isinstance(status, int)
        return elapsed, _Reply(status, parsed)

    return asyncio.run(call())


def _configure_mail(monkeypatch, server: _SlowGreetingServer, *, ssl: bool, tls: bool) -> None:
    monkeypatch.setattr(config, "SMTP_HOST", "127.0.0.1")
    monkeypatch.setattr(config, "SMTP_PORT", server.port)
    monkeypatch.setattr(config, "SMTP_FROM", "noreply@example.com")
    monkeypatch.setattr(config, "SMTP_USER", "")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "")
    monkeypatch.setattr(config, "SMTP_SSL", ssl)
    monkeypatch.setattr(config, "SMTP_TLS", tls)
    monkeypatch.setattr(config, "PUBLIC_APP_URL", "https://lims.example")
    monkeypatch.setattr(config, "PASSWORD_RESET_TTL_MINUTES", 60)
    monkeypatch.setattr(config, "PASSWORD_RESET_MAX_PER_HOUR", 1)
    assert reset_service.email_reset_configured() is True


def _assert_same_clock(samples: dict[str, tuple[float, object]]) -> None:
    bodies = []
    statuses = []
    elapsed = {}
    for label, (seconds, response) in samples.items():
        elapsed[label] = round(seconds, 3)
        statuses.append(response.status_code)
        bodies.append(response.json())
    spread = max(seconds for seconds, _response in samples.values()) - min(
        seconds for seconds, _response in samples.values()
    )
    assert len(set(statuses)) == 1, (statuses, elapsed)
    assert len({str(body) for body in bodies}) == 1, (bodies, elapsed)
    assert statuses[0] == 200
    assert bodies[0]["message"] == reset_service.generic_message()
    assert spread < MAX_SPREAD_SECONDS, (
        f"password-reset response time depends on the address "
        f"(spread {spread:.3f}s, banner {BANNER_DELAY_SECONDS:.1f}s): {elapsed}"
    )


@pytest.mark.parametrize(
    ("ssl", "tls"),
    [
        (False, False),
        (False, True),
        (True, False),
    ],
)
def test_reset_response_time_ignores_whether_the_address_is_active(
    timing_app, monkeypatch, ssl: bool, tls: bool
):
    app, session = timing_app
    tag = f"{int(ssl)}{int(tls)}-{uuid.uuid4().hex[:8]}"
    active_email = f"active-{tag}@example.com"
    inactive_email = f"inactive-{tag}@example.com"
    _add_user(session, active_email, active=True)
    _add_user(session, inactive_email, active=False)
    _add_user(session, f"Case-{tag}@example.com", active=True)
    _add_user(session, f"case-{tag}@example.com", active=True)

    server = _SlowGreetingServer(BANNER_DELAY_SECONDS)
    try:
        _configure_mail(monkeypatch, server, ssl=ssl, tls=tls)
        # No Authorization header. The route does not require a session.
        _post(app, f"warmup-{tag}@example.com")
        samples = {
            "unknown": _post(app, f"nobody-{tag}@example.com"),
            "inactive": _post(app, inactive_email),
            "ambiguous": _post(app, f"CASE-{tag}@example.com"),
            "active": _post(app, active_email),
        }
        if not ssl and not tls:
            # The hourly cap returns before SMTP. It has to cost the same as
            # the first send, or a second request still identifies the account.
            samples["capped"] = _post(app, active_email)
        _assert_same_clock(samples)
    finally:
        server.close()
