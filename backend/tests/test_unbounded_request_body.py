"""Request bodies must be refused above the 10 MiB cap before the rest is read.

The cap is the one already used at the frontend proxy
(``frontend/nginx.conf`` ``client_max_body_size 10m``) and for uploads
(``backend/app/core/uploads.py`` ``MAX_UPLOAD_FILE_BYTES``). Sign-in username
and password must also be bounded: username at the ``users.username`` column
width (255) and password at the length already required for a reset
(``PasswordResetConfirmRequest.new_password`` max_length 256).

These tests fail while the API process will keep reading a body with no
ceiling, including on the port ``docker-compose.yml`` publishes. They pass
once a body over the cap is rejected with 413 before the remainder is
delivered and before the password check runs.

Multipart routes are not part of this bug. Starlette's form parser, which
FastAPI calls with no override, caps each part at 1 MiB. A non-form content
type on those routes does not read the body. The routes are:

- POST /v1/data-parsers/test
- POST /v1/data-parsers/{parser_id}/setup-files
- POST /v1/lims-runs/{run_id}/import-file
- POST /v1/sop-parse
- POST /v1/configuring-agent/configurations/{configuration_id}/documents
"""
from __future__ import annotations

import json
import os
import re
import select
import socket
import threading
import time
from typing import Iterator

# Set before importing the app. Values are placeholders, not secrets.
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("ALLOW_INSECURE_DEFAULTS", "true")
os.environ.setdefault("SECRET_KEY", "pytest-secret-key-not-for-production")
os.environ.setdefault("EMBEDDING_PROVIDER", "stub")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql://lims_app@127.0.0.1:5432/lims_db",
)

import pytest
import uvicorn
from fastapi.params import Form

from app.database import get_db
from app.main import app
from app.routers import auth as auth_router

# 10 MiB. nginx ``10m`` and MAX_UPLOAD_FILE_BYTES.
MAX_REQUEST_BODY_BYTES = 10 * 1024 * 1024
# models/user.py: username = Column(String(255)).
MAX_LOGIN_USERNAME_LENGTH = 255
# schemas/auth.py PasswordResetConfirmRequest.new_password max_length.
MAX_LOGIN_PASSWORD_LENGTH = 256
# Bytes a correct reader may already have accepted past the cap (in-flight
# chunk plus socket buffer) and still be a pass.
_SLACK_BYTES = 1024 * 1024
# How far past the cap the client is willing to go. A server that keeps
# reading reaches this. A server that stops at the cap does not.
_OVERSHOOT_BYTES = 4 * 1024 * 1024
_CHUNK = 64 * 1024
_PATH_PARAM = re.compile(r"\{[^}]+\}")


def _json_routes() -> list[tuple[str, str]]:
    """Every POST/PUT/PATCH route whose body FastAPI reads as JSON."""
    found: list[tuple[str, str]] = []
    for route in app.routes:
        body = getattr(route, "body_field", None)
        methods = getattr(route, "methods", None) or set()
        if body is None or isinstance(body.field_info, Form):
            continue
        path = _PATH_PARAM.sub("00000000-0000-0000-0000-000000000001", route.path)
        for method in sorted(methods):
            if method in {"POST", "PUT", "PATCH"}:
                found.append((method, path))
    return found


def _start_server(http: str) -> tuple[uvicorn.Server, threading.Thread, int]:
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=0,
        log_level="error",
        access_log=False,
        http=http,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name=f"uvicorn-{http}", daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if server.started and server.servers:
            sock = server.servers[0].sockets[0]
            return server, thread, sock.getsockname()[1]
        if not thread.is_alive():
            raise RuntimeError(f"uvicorn ({http}) exited during startup")
        time.sleep(0.02)
    raise RuntimeError(f"uvicorn ({http}) did not start")


def _stop_server(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def httptools_port() -> Iterator[int]:
    server, thread, port = _start_server("httptools")
    try:
        yield port
    finally:
        _stop_server(server, thread)


@pytest.fixture(scope="module")
def h11_port() -> Iterator[int]:
    server, thread, port = _start_server("h11")
    try:
        yield port
    finally:
        _stop_server(server, thread)


def _status_line(buf: bytes) -> int | None:
    if b"HTTP/" not in buf:
        return None
    line = buf.split(b"\r\n", 1)[0]
    parts = line.split()
    if len(parts) < 2:
        return None
    try:
        return int(parts[1])
    except ValueError:
        return None


def _post_body(
    port: int,
    method: str,
    path: str,
    *,
    payload: bytes,
    chunked: bool,
    stop_after: int | None,
    wait_for_status: bool,
) -> tuple[int | None, int]:
    """Send ``payload`` and return ``(status or None, body bytes accepted)``.

    ``stop_after`` limits how many body bytes are written. The caller uses
    that to prove the server answered before the rest of the body was sent.
    ``wait_for_status`` keeps reading after the body is finished.
    """
    sock = socket.create_connection(("127.0.0.1", port))
    sock.setblocking(False)
    limit = len(payload) if stop_after is None else min(stop_after, len(payload))
    headers = [
        f"{method} {path} HTTP/1.1",
        "Host: 127.0.0.1",
        "Content-Type: application/json",
        "Connection: keep-alive",
    ]
    if chunked:
        headers.append("Transfer-Encoding: chunked")
    else:
        headers.append(f"Content-Length: {len(payload)}")
    pending: list[bytes] = [("\r\n".join(headers) + "\r\n\r\n").encode()]
    body_sent = 0
    terminator_queued = False
    buf = b""
    start = time.monotonic()
    body_done_at: float | None = None
    try:
        while time.monotonic() - start < 15 and _status_line(buf) is None:
            # stop_after leaves the chunked body unfinished on purpose.
            body_done = body_sent >= limit and (
                not chunked or terminator_queued or stop_after is not None
            )
            want_write = not body_done or bool(pending)
            readable, writable, _ = select.select(
                [sock], [sock] if want_write else [], [], 0.05
            )
            if sock in readable:
                try:
                    piece = sock.recv(65536)
                except BlockingIOError:
                    piece = b""
                if piece:
                    buf += piece
                if _status_line(buf) is not None:
                    break
            if pending and sock in writable:
                try:
                    n = sock.send(pending[0])
                except BlockingIOError:
                    n = 0
                if n:
                    pending[0] = pending[0][n:]
                    if not pending[0]:
                        pending.pop(0)
                continue
            if body_sent < limit and sock in writable:
                raw = payload[body_sent : body_sent + _CHUNK]
                if chunked:
                    pending.append(f"{len(raw):x}\r\n".encode() + raw + b"\r\n")
                else:
                    pending.append(raw)
                body_sent += len(raw)
                continue
            if chunked and body_sent >= limit and not terminator_queued and stop_after is None:
                pending.append(b"0\r\n\r\n")
                terminator_queued = True
                continue
            if body_done and body_done_at is None:
                body_done_at = time.monotonic()
            if not wait_for_status and body_done_at is not None:
                if time.monotonic() - body_done_at >= 0.5:
                    break
            if wait_for_status and body_done_at is not None:
                if time.monotonic() - body_done_at >= 8:
                    break
    finally:
        sock.close()
    return _status_line(buf), body_sent


def _assert_rejected_early(port: int, method: str, path: str, *, chunked: bool) -> None:
    target = MAX_REQUEST_BODY_BYTES + _OVERSHOOT_BYTES
    payload = b"a" * target
    status, sent = _post_body(
        port,
        method,
        path,
        payload=payload,
        chunked=chunked,
        stop_after=target,
        wait_for_status=False,
    )
    assert status == 413, (
        f"{method} {path} did not refuse the body while the client still "
        f"had bytes to send (status={status}, body_bytes_accepted={sent}, "
        f"chunked={chunked})"
    )
    assert sent <= MAX_REQUEST_BODY_BYTES + _SLACK_BYTES, (
        f"{method} {path} accepted {sent} body bytes before refusing, "
        f"past the {MAX_REQUEST_BODY_BYTES} byte cap"
    )


class _Row:
    def first(self) -> None:
        return None


class _User:
    """Stand-in account so login can reach the password check."""

    password_hash = "not-a-stored-hash"
    active = True
    id = "00000000-0000-0000-0000-000000000001"
    username = "user"
    email = "user@example.com"
    client_id = None
    password_epoch = 0
    must_change_password = False

    class role:  # noqa: N801 - attribute name the handler reads
        name = "admin"


class _Query:
    def options(self, *_args: object, **_kwargs: object) -> "_Query":
        return self

    def filter(self, *_args: object, **_kwargs: object) -> "_Query":
        return self

    def count(self) -> int:
        return 1

    def first(self) -> _User:
        return _User()


class _Session:
    info: dict[str, object] = {}

    def execute(self, *_args: object, **_kwargs: object) -> _Row:
        return _Row()

    def query(self, *_args: object, **_kwargs: object) -> _Query:
        return _Query()

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def add(self, *_args: object, **_kwargs: object) -> None:
        return None

    def close(self) -> None:
        return None


def _db_override() -> Iterator[_Session]:
    yield _Session()


@pytest.fixture
def password_spy(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Record the length of each password handed to the login check."""
    seen: list[int] = []

    def _spy(plain: str, hashed: str) -> bool:
        seen.append(len(plain))
        return False

    monkeypatch.setattr(auth_router, "verify_password", _spy)
    return seen


@pytest.fixture
def login_db_without_postgres() -> Iterator[None]:
    app.dependency_overrides[get_db] = _db_override
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_db, None)


def _login_json(username: str, password: str) -> bytes:
    return json.dumps({"username": username, "password": password}).encode()


def test_chunked_login_is_rejected_before_the_rest_of_the_body(
    httptools_port: int,
) -> None:
    _assert_rejected_early(httptools_port, "POST", "/auth/login", chunked=True)


def test_content_length_login_is_rejected_before_the_rest_of_the_body(
    httptools_port: int,
) -> None:
    _assert_rejected_early(httptools_port, "POST", "/auth/login", chunked=False)


def test_h11_chunked_login_is_rejected_before_the_rest_of_the_body(
    h11_port: int,
) -> None:
    _assert_rejected_early(h11_port, "POST", "/auth/login", chunked=True)


def test_chunked_samples_create_is_rejected_before_the_rest_of_the_body(
    httptools_port: int,
) -> None:
    """Same missing cap on a route that is not sign-in. The body is read before auth."""
    _assert_rejected_early(httptools_port, "POST", "/samples/", chunked=True)


def test_every_json_body_route_rejects_a_chunked_body_above_the_cap(
    httptools_port: int,
) -> None:
    failures: list[str] = []
    routes = _json_routes()
    assert ("POST", "/auth/login") in routes
    for method, path in routes:
        try:
            _assert_rejected_early(httptools_port, method, path, chunked=True)
        except AssertionError as exc:
            failures.append(str(exc))
    assert not failures, (
        f"{len(failures)} of {len(routes)} JSON body routes still read past "
        f"the cap:\n" + "\n".join(failures[:12])
    )


def test_body_at_the_cap_is_not_refused_for_size(httptools_port: int) -> None:
    """Exactly 10 MiB is inside the cap. Only a larger body is refused."""
    prefix = b'{"username":"user","password":"'
    suffix = b'"}'
    filler = MAX_REQUEST_BODY_BYTES - len(prefix) - len(suffix)
    body = prefix + (b"a" * filler) + suffix
    assert len(body) == MAX_REQUEST_BODY_BYTES
    status, sent = _post_body(
        httptools_port,
        "POST",
        "/auth/login",
        payload=body,
        chunked=False,
        stop_after=None,
        wait_for_status=True,
    )
    assert sent == len(body)
    assert status is not None and status != 413, status


def test_oversize_login_does_not_reach_the_password_check(
    httptools_port: int,
    password_spy: list[int],
    login_db_without_postgres: None,
) -> None:
    """A finished body one byte over the cap is refused before verify_password."""
    total = MAX_REQUEST_BODY_BYTES + 1
    prefix = b'{"username":"user","password":"'
    suffix = b'"}'
    filler = total - len(prefix) - len(suffix)
    body = prefix + (b"a" * filler) + suffix
    assert len(body) == total
    status, _sent = _post_body(
        httptools_port,
        "POST",
        "/auth/login",
        payload=body,
        chunked=True,
        stop_after=None,
        wait_for_status=True,
    )
    assert status == 413, status
    assert password_spy == [], (
        "password check ran on a body over the cap; lengths=" + str(password_spy)
    )


def test_login_rejects_username_and_password_over_the_short_maximum(
    httptools_port: int,
    password_spy: list[int],
    login_db_without_postgres: None,
) -> None:
    long_user, _sent = _post_body(
        httptools_port,
        "POST",
        "/auth/login",
        payload=_login_json("u" * (MAX_LOGIN_USERNAME_LENGTH + 1), "placeholder-password"),
        chunked=False,
        stop_after=None,
        wait_for_status=True,
    )
    long_password, _sent = _post_body(
        httptools_port,
        "POST",
        "/auth/login",
        payload=_login_json("user", "p" * (MAX_LOGIN_PASSWORD_LENGTH + 1)),
        chunked=False,
        stop_after=None,
        wait_for_status=True,
    )
    assert long_user == 422, long_user
    assert long_password == 422, long_password
    assert password_spy == [], password_spy
    at_cap, _sent = _post_body(
        httptools_port,
        "POST",
        "/auth/login",
        payload=_login_json(
            "u" * MAX_LOGIN_USERNAME_LENGTH,
            "p" * MAX_LOGIN_PASSWORD_LENGTH,
        ),
        chunked=False,
        stop_after=None,
        wait_for_status=True,
    )
    assert at_cap != 422, at_cap
