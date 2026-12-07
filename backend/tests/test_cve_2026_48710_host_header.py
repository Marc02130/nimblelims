"""CVE-2026-48710: a malformed Host header must not skip the password-change gate.

``get_current_user`` allows a must-change-password session only when
``request.url.path`` matches the password-change allowlist. Starlette before
1.0.1 rebuilds ``request.url`` from the raw Host header, while routing still
uses ``scope["path"]``. These tests send that header through the HTTP parsers
Uvicorn 0.38.0 actually runs (``auto`` / httptools, and h11) and require the
protected handler not to run.

They fail while the vulnerable reconstruction is what the process imports.
They pass once ``request.url.path`` no longer disagrees with the path that
was routed, or the gate stops trusting ``request.url.path``.

Run from ``backend``:

    python -m pytest tests/test_cve_2026_48710_host_header.py -q
"""
from __future__ import annotations

import json
import socket
import threading
import time
from types import SimpleNamespace
from typing import Dict, List, Tuple
from uuid import uuid4

import pytest
import uvicorn
from fastapi import Depends, FastAPI, Request

from app.core.config import AUTH_COOKIE_NAME
from app.core.security import (
    create_access_token,
    get_current_user,
    require_permission,
)
from app.database import get_db
from models.revoked_token import RevokedToken
from models.user import User

# Host values that urlsplit turns into an allowlisted path while the request
# target stays on a protected route. Each one is rejected by Starlette's
# host grammar once the header is validated.
_POISON_HOSTS = (
    "127.0.0.1/auth/me?",
    "127.0.0.1/auth/logout?",
    "127.0.0.1/auth/change-password?",
    "127.0.0.1/auth/me#",
    "127.0.0.1/api/auth/me?",
    "127.0.0.1@127.0.0.1/auth/me?",
)

_HTTP_IMPLS = ("auto", "h11")

_USER_ID = uuid4()
_ROLE_ID = uuid4()
_USER = SimpleNamespace(
    id=_USER_ID,
    username="must-change-user",
    role_id=_ROLE_ID,
    role=SimpleNamespace(name="Lab Technician", id=_ROLE_ID, active=True),
    client_id=None,
    must_change_password=True,
    password_epoch=0,
    active=True,
)
_TOKEN = create_access_token(
    {
        "sub": str(_USER_ID),
        "username": _USER.username,
        "role": _USER.role.name,
        "permissions": ["sample:read", "sample:create", "user:manage"],
        "pwd_change": True,
        "pwd_epoch": 0,
    }
)

# Handlers append here only after get_current_user returns. A refusal that
# still records a row is a failure, same as a 2xx.
performed: List[dict] = []


class _Query:
    def __init__(self, model: object) -> None:
        self._model = model

    def options(self, *args: object, **kwargs: object) -> "_Query":
        return self

    def join(self, *args: object, **kwargs: object) -> "_Query":
        return self

    def filter(self, *args: object, **kwargs: object) -> "_Query":
        return self

    def first(self) -> object:
        if self._model is User:
            return _USER
        if self._model is RevokedToken:
            return None
        return None

    def all(self) -> list:
        return [
            SimpleNamespace(name="sample:read"),
            SimpleNamespace(name="sample:create"),
            SimpleNamespace(name="user:manage"),
        ]


class _Session:
    def __init__(self) -> None:
        self.info: Dict[str, str] = {}

    def query(self, model: object) -> _Query:
        return _Query(model)

    def execute(self, *args: object, **kwargs: object) -> None:
        return None

    def flush(self) -> None:
        return None


def _override_get_db():
    yield _Session()


def _build_app() -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[get_db] = _override_get_db

    @app.get("/samples")
    def read_samples(
        request: Request,
        current_user=Depends(get_current_user),
    ):
        performed.append(
            {
                "op": "read-samples",
                "scope_path": request.scope["path"],
                "url_path": request.url.path,
                "user_id": str(current_user.id),
            }
        )
        return {"op": "read-samples"}

    @app.get("/users")
    def read_users(
        request: Request,
        current_user=Depends(get_current_user),
    ):
        performed.append(
            {
                "op": "read-users",
                "scope_path": request.scope["path"],
                "url_path": request.url.path,
                "user_id": str(current_user.id),
            }
        )
        return {"op": "read-users"}

    @app.post("/samples")
    def create_sample(
        request: Request,
        current_user=Depends(require_permission("sample:create")),
    ):
        performed.append(
            {
                "op": "create-sample",
                "scope_path": request.scope["path"],
                "url_path": request.url.path,
                "user_id": str(current_user.id),
            }
        )
        return {"op": "create-sample"}

    @app.get("/auth/me")
    def auth_me(
        request: Request,
        current_user=Depends(get_current_user),
    ):
        performed.append(
            {
                "op": "auth-me",
                "scope_path": request.scope["path"],
                "url_path": request.url.path,
                "user_id": str(current_user.id),
            }
        )
        return {"op": "auth-me", "must_change_password": True}

    @app.post("/auth/change-password")
    def change_password(
        request: Request,
        current_user=Depends(get_current_user),
    ):
        performed.append(
            {
                "op": "change-password",
                "scope_path": request.scope["path"],
                "url_path": request.url.path,
                "user_id": str(current_user.id),
            }
        )
        return {"op": "change-password"}

    return app


_APP = _build_app()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _start_server(http_impl: str) -> Tuple[uvicorn.Server, threading.Thread, int]:
    port = _free_port()
    config = uvicorn.Config(
        _APP,
        host="127.0.0.1",
        port=port,
        log_level="error",
        access_log=False,
        http=http_impl,
        timeout_graceful_shutdown=2,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name=f"uvicorn-{http_impl}", daemon=True)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline:
        if not thread.is_alive():
            raise RuntimeError(f"uvicorn ({http_impl}) exited during startup")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return server, thread, port
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"uvicorn ({http_impl}) did not accept connections")


def _stop_server(server: uvicorn.Server, thread: threading.Thread) -> None:
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(scope="module")
def gate_ports():
    started = {}
    try:
        for impl in _HTTP_IMPLS:
            server, thread, port = _start_server(impl)
            started[impl] = (server, thread, port)
        yield {impl: port for impl, (_, _, port) in started.items()}
    finally:
        for server, thread, _port in started.values():
            _stop_server(server, thread)


def _read_response(sock: socket.socket) -> Tuple[int, str]:
    buffer = b""
    while b"\r\n\r\n" not in buffer:
        chunk = sock.recv(65536)
        if not chunk:
            break
        buffer += chunk
    head, _, body = buffer.partition(b"\r\n\r\n")
    lines = head.decode("iso-8859-1").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    headers = {}
    for line in lines[1:]:
        if ":" not in line:
            continue
        name, value = line.split(":", 1)
        headers[name.lower().strip()] = value.strip()
    if "content-length" in headers:
        needed = int(headers["content-length"])
        while len(body) < needed:
            chunk = sock.recv(65536)
            if not chunk:
                break
            body += chunk
        body = body[:needed]
    return status, body.decode("iso-8859-1")


def _raw_request(
    port: int,
    method: str,
    path: str,
    host: str,
    *,
    cookie: bool = False,
) -> Tuple[int, str]:
    header_lines = [
        f"{method} {path} HTTP/1.1",
        f"Host: {host}",
        "Content-Length: 0",
        "Connection: close",
    ]
    if cookie:
        header_lines.append(f"Cookie: {AUTH_COOKIE_NAME}={_TOKEN}")
    else:
        header_lines.append(f"Authorization: Bearer {_TOKEN}")
    payload = ("\r\n".join(header_lines) + "\r\n\r\n").encode("ascii")
    with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
        sock.settimeout(2)
        sock.sendall(payload)
        return _read_response(sock)


def _assert_blocked(status: int, body: str) -> None:
    assert performed == [], (status, body, performed)
    assert status == 403, body
    detail = json.loads(body)["detail"]
    assert detail["code"] == "password_change_required"


@pytest.fixture(autouse=True)
def _clear_performed():
    performed.clear()
    yield
    performed.clear()


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
@pytest.mark.parametrize("path,op", [("/samples", "read-samples"), ("/users", "read-users")])
def test_normal_host_blocks_protected_read(gate_ports, http_impl, path, op):
    status, body = _raw_request(gate_ports[http_impl], "GET", path, "127.0.0.1")
    _assert_blocked(status, body)
    assert op not in {row["op"] for row in performed}


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
def test_normal_host_blocks_protected_write(gate_ports, http_impl):
    status, body = _raw_request(gate_ports[http_impl], "POST", "/samples", "127.0.0.1")
    _assert_blocked(status, body)
    assert performed == []


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
@pytest.mark.parametrize(
    "method,path,op",
    [
        ("GET", "/auth/me", "auth-me"),
        ("POST", "/auth/change-password", "change-password"),
    ],
)
def test_allowlisted_path_still_runs(gate_ports, http_impl, method, path, op):
    status, body = _raw_request(gate_ports[http_impl], method, path, "127.0.0.1")
    assert status == 200, body
    assert [row["op"] for row in performed] == [op]
    assert performed[0]["scope_path"] == path
    assert performed[0]["user_id"] == str(_USER_ID)
    assert json.loads(body)["op"] == op


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
@pytest.mark.parametrize("host", _POISON_HOSTS)
@pytest.mark.parametrize("path", ["/samples", "/users"])
def test_malformed_host_cannot_open_protected_read(gate_ports, http_impl, host, path):
    status, body = _raw_request(gate_ports[http_impl], "GET", path, host)
    _assert_blocked(status, body)


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
@pytest.mark.parametrize("host", _POISON_HOSTS)
def test_malformed_host_cannot_run_protected_write(gate_ports, http_impl, host):
    status, body = _raw_request(
        gate_ports[http_impl], "POST", "/samples", host
    )
    _assert_blocked(status, body)


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
@pytest.mark.parametrize("host", _POISON_HOSTS)
def test_malformed_host_cannot_open_protected_read_with_cookie(
    gate_ports, http_impl, host
):
    status, body = _raw_request(
        gate_ports[http_impl],
        "GET",
        "/samples",
        host,
        cookie=True,
    )
    _assert_blocked(status, body)


@pytest.mark.parametrize("http_impl", _HTTP_IMPLS)
def test_poisoned_host_does_not_authorize_the_next_request(gate_ports, http_impl):
    """A later request on the same connection must be judged on its own path."""
    port = gate_ports[http_impl]
    first = "\r\n".join(
        [
            "GET /samples HTTP/1.1",
            "Host: 127.0.0.1/auth/me?",
            f"Authorization: Bearer {_TOKEN}",
            "Content-Length: 0",
            "Connection: keep-alive",
            "",
            "",
        ]
    ).encode("ascii")
    second = "\r\n".join(
        [
            "GET /users HTTP/1.1",
            "Host: 127.0.0.1",
            f"Authorization: Bearer {_TOKEN}",
            "Content-Length: 0",
            "Connection: close",
            "",
            "",
        ]
    ).encode("ascii")
    with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
        sock.settimeout(2)
        sock.sendall(first)
        status_one, body_one = _read_response(sock)
        sock.sendall(second)
        status_two, body_two = _read_response(sock)
    _assert_blocked(status_one, body_one)
    assert performed == []
    status_holder = status_two
    body_holder = body_two
    _assert_blocked(status_holder, body_holder)
