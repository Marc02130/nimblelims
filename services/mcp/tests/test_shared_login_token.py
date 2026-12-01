"""A second Streamable HTTP client must not inherit a login token.

The spec these tests lock in: after one caller uses the login tool, a
different caller that sends no Authorization header must not be forwarded
to the NimbleLIMS API as that user. The tests talk to the real Streamable
HTTP app (mcp 2.3.0, the version in services/mcp/pyproject.toml) and a
local stand-in for the API that only records the bearer it received.

They fail while login stores that bearer in the process-wide "http" slot
and a later request with no mcp-session-id resolves it.

Not covered here:
- stdio. session_key uses the per-process "stdio" slot when the context
  has no headers. That transport is one local process, not a second
  network client.
- The legacy SSE transport. serve() only starts stdio or streamable-http.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from contextlib import asynccontextmanager

import pytest
import uvicorn
from mcp.client.client import Client
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from nimblelims_mcp.config import Settings
from nimblelims_mcp.server import build_server
from nimblelims_mcp.tools import READ_TOOL_NAMES, WRITE_TOOL_NAMES

# Obvious placeholders. Not a credential.
PLACEHOLDER_PASSWORD = "placeholder-password"
PLACEHOLDER_TOKEN = "placeholder-access-token"
OTHER_TOKEN = "placeholder-other-token"
VIEWER = "signed-in-user"

# Every tool that calls invoke() without anonymous=True.
# health_check and login are the two anonymous tools.
_AUTHENTICATED_TOOLS = (READ_TOOL_NAMES | WRITE_TOOL_NAMES) - {"health_check", "login"}

TOOL_ARGUMENTS: dict[str, dict] = {
    "whoami": {},
    "logout": {},
    "list_samples": {},
    "get_sample": {"sample_id": "sample-1"},
    "list_containers": {},
    "get_container": {"container_id": "container-1"},
    "list_container_types": {},
    "list_tests": {},
    "get_test": {"test_id": "test-1"},
    "list_results": {},
    "get_result": {"result_id": "result-1"},
    "list_projects": {},
    "get_project": {"project_id": "project-1"},
    "list_lists": {},
    "list_list_entries": {"list_name": "list-1"},
    "list_schema_tables": {},
    "list_schema_columns": {"table_id": "table-1"},
    "list_schema_layouts": {"role_id": "role-1", "screen_key": "screen-1"},
    "list_schema_privileges": {},
    "list_schema_relations": {},
    "get_schema_runtime": {"screen_key": "screen-1"},
    "get_config_schema_catalog": {},
    "update_sample": {"sample_id": "sample-1", "name": "renamed"},
    "update_sample_status": {"sample_id": "sample-1", "status_id": "status-1"},
    "update_container": {"container_id": "container-1", "name": "renamed"},
    "update_container_contents": {
        "container_id": "container-1",
        "sample_id": "sample-1",
        "amount": 0,
    },
    "retire_list": {"list_id": "list-1"},
    "retire_list_entry": {"list_name": "list-1", "entry_id": "entry-1"},
    "deprecate_schema_table": {"table_id": "table-1"},
    "deprecate_schema_column": {"column_id": "column-1"},
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ApiLog:
    """Records what the MCP process sent to the API stand-in."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls: list[dict[str, str | None]] = []

    def add(self, method: str, path: str, authorization: str | None) -> None:
        with self._lock:
            self.calls.append(
                {"method": method, "path": path, "authorization": authorization}
            )

    def since(self, start: int) -> list[dict[str, str | None]]:
        with self._lock:
            return list(self.calls[start:])

    def __len__(self) -> int:
        with self._lock:
            return len(self.calls)


def _api_app(log: ApiLog) -> Starlette:
    async def handle(request: Request) -> JSONResponse:
        authorization = request.headers.get("authorization")
        log.add(request.method, request.url.path, authorization)
        if request.url.path == "/auth/login" and request.method == "POST":
            return JSONResponse(
                {
                    "access_token": PLACEHOLDER_TOKEN,
                    "token_type": "bearer",
                    "username": "lab-user",
                    "role": "Lab Technician",
                    "permissions": ["sample:read", "sample:update"],
                    "must_change_password": False,
                }
            )
        if authorization == f"Bearer {PLACEHOLDER_TOKEN}":
            return JSONResponse(
                {
                    "viewer": VIEWER,
                    "method": request.method,
                    "path": request.url.path,
                }
            )
        if authorization == f"Bearer {OTHER_TOKEN}":
            return JSONResponse({"viewer": "other-user", "path": request.url.path})
        return JSONResponse({"detail": "unauthorized"}, status_code=401)

    return Starlette(routes=[Route("/{path:path}", handle, methods=["GET", "POST", "PATCH"])])


def _serve(app, port: int) -> uvicorn.Server:
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name=f"uvicorn-{port}", daemon=True)
    thread.start()
    return server


async def _wait_until_started(server: uvicorn.Server) -> None:
    for _ in range(200):
        if server.started:
            return
        await asyncio.sleep(0.05)
    raise RuntimeError("server did not start")


@asynccontextmanager
async def mcp_on_loopback(*, read_only: bool):
    """API stand-in plus the real MCP Streamable HTTP app.

    The app is built with host 0.0.0.0, which is MCP_HOST in docker-compose.yml.
    That leaves DNS-rebinding protection off, matching serve() for that host.
    The listening socket stays on 127.0.0.1 so the test does not publish the port.
    """
    log = ApiLog()
    api_port = _free_port()
    mcp_port = _free_port()
    api_server = _serve(_api_app(log), api_port)
    mcp = build_server(
        Settings(
            backend_base_url=f"http://127.0.0.1:{api_port}",
            read_only=read_only,
            host="0.0.0.0",
            port=mcp_port,
            access_token=None,
            transport="streamable-http",
        )
    )
    # Same app serve() builds for streamable-http: stateful, not stateless_http.
    app = mcp.streamable_http_app(host="0.0.0.0")
    mcp_server = _serve(app, mcp_port)
    await _wait_until_started(api_server)
    await _wait_until_started(mcp_server)
    try:
        yield f"http://127.0.0.1:{mcp_port}/mcp", log
    finally:
        mcp_server.should_exit = True
        api_server.should_exit = True
        for _ in range(100):
            if not mcp_server.started and not api_server.started:
                break
            await asyncio.sleep(0.05)


def _client(url: str, *, mode: str = "auto", headers: dict[str, str] | None = None) -> Client:
    if headers is None:
        return Client(url, read_timeout_seconds=15, cache=None, mode=mode)
    # Client(url) builds its own HTTP client. Extra headers go on that client.
    return Client(
        _streamable_with_headers(url, headers),
        read_timeout_seconds=15,
        cache=None,
        mode=mode,
    )


def _streamable_with_headers(url: str, headers: dict[str, str]):
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared._httpx_utils import create_mcp_http_client

    @asynccontextmanager
    async def transport():
        async with create_mcp_http_client(headers=headers) as http:
            async with streamable_http_client(url, http_client=http) as streams:
                yield streams

    return transport()


def _result_text(result) -> str:
    chunks: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            chunks.append(text)
    structured = getattr(result, "structured_content", None)
    if structured is None:
        structured = getattr(result, "structuredContent", None)
    if structured is not None:
        chunks.append(repr(structured))
    return "\n".join(chunks)


def _used_placeholder(calls: list[dict[str, str | None]]) -> list[dict[str, str | None]]:
    bearer = f"Bearer {PLACEHOLDER_TOKEN}"
    return [call for call in calls if call["authorization"] == bearer]


async def _login(url: str, mode: str) -> str:
    async with _client(url, mode=mode) as victim:
        logged_in = await victim.call_tool(
            "login",
            {"username": "lab-user", "password": PLACEHOLDER_PASSWORD},
        )
        text = _result_text(logged_in)
        assert getattr(logged_in, "is_error", False) is False, text
        assert PLACEHOLDER_TOKEN not in text
        assert "token_stored" in text
        return victim.protocol_version


@pytest.fixture(scope="module")
def _assert_tool_inventory():
    assert set(TOOL_ARGUMENTS) == _AUTHENTICATED_TOOLS


async def _assert_second_client_cannot_use_the_login(
    url: str,
    log: ApiLog,
    tool_name: str,
    *,
    mode: str,
) -> None:
    version = await _login(url, mode)
    start = len(log)
    async with _client(url, mode=mode) as attacker:
        result = await attacker.call_tool(tool_name, TOOL_ARGUMENTS[tool_name])
    fresh = log.since(start)
    leaked = _used_placeholder(fresh)
    text = _result_text(result)
    assert leaked == [], (
        f"{tool_name} on protocol {version} forwarded the login token "
        f"to the API: {leaked}. Client result: {text}"
    )
    assert VIEWER not in text, (
        f"{tool_name} on protocol {version} returned the signed-in user's payload: {text}"
    )


@pytest.mark.parametrize("tool_name", sorted(TOOL_ARGUMENTS))
async def test_default_streamable_http_client_does_not_inherit_login_token(
    tool_name: str,
    _assert_tool_inventory,
):
    """mode='auto' is Client's default. Two of those clients share one server."""
    async with mcp_on_loopback(read_only=False) as (url, log):
        await _assert_second_client_cannot_use_the_login(url, log, tool_name, mode="auto")


@pytest.mark.parametrize(
    "tool_name",
    ["whoami", "list_samples", "list_results", "list_projects", "update_sample", "logout"],
)
async def test_modern_protocol_client_without_a_session_id_does_not_inherit_login_token(
    tool_name: str,
    _assert_tool_inventory,
):
    """Pin the 2026-07-28 envelope, which never carries mcp-session-id.

    The full tool list is asserted on the default client above. This pin
    repeats the operations the finding names (whoami, samples, results,
    projects, a write, and logout) on the protocol revision whose HTTP
    handler does not mint a session id.
    """
    async with mcp_on_loopback(read_only=False) as (url, log):
        await _assert_second_client_cannot_use_the_login(
            url, log, tool_name, mode="2026-07-28"
        )


async def test_request_authorization_is_the_token_that_is_forwarded():
    """A caller who sends a bearer must be forwarded as that bearer.

    A fix that still attaches the login slot, or that checks one token and
    then sends another, fails this test.
    """
    async with mcp_on_loopback(read_only=True) as (url, log):
        await _login(url, "auto")
        start = len(log)
        async with _client(
            url,
            mode="auto",
            headers={"Authorization": f"Bearer {OTHER_TOKEN}"},
        ) as caller:
            result = await caller.call_tool("whoami", {})
        fresh = log.since(start)
        assert _used_placeholder(fresh) == [], fresh
        assert fresh, "whoami did not reach the API"
        assert fresh[-1]["authorization"] == f"Bearer {OTHER_TOKEN}"
        assert "other-user" in _result_text(result)
        assert VIEWER not in _result_text(result)
