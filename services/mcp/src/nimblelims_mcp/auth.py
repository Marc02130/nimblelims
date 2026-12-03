"""Where the caller's NimbleLIMS JWT comes from. Tokens stay in memory."""

import ipaddress
from typing import Any

from mcp.server.connection import Connection

_STATE_KEY = "nimblelims_mcp.access_token"


class TokenSlot:
    """One place a `login` token may live. Bound once per tool call."""

    def __init__(self, holder: dict[str, Any]):
        self._holder = holder

    def get(self) -> str | None:
        return self._holder.get(_STATE_KEY)

    def set(self, token: str) -> None:
        self._holder[_STATE_KEY] = token

    def discard(self, token: str) -> None:
        if self._holder.get(_STATE_KEY) == token:
            self._holder.pop(_STATE_KEY, None)


class TokenStore:
    """Resolve a Bearer token for one tool call.

    Order: Authorization header on this MCP request, then a token `login`
    stored for this caller, then NIMBLELIMS_ACCESS_TOKEN.

    On stdio the process has one local client, so `login` keeps one token
    for the process. On Streamable HTTP a `login` token is kept only on the
    server-side connection of a session this server issued (the
    `mcp-session-id` the session manager minted and checks). Requests on
    the 2026-07-28 protocol, and stateless requests, get a new connection
    each time, so there is nowhere to keep a token and `login` refuses to
    store one. A token never falls back to process-wide state on HTTP.

    NIMBLELIMS_ACCESS_TOKEN is the operator's own token. It applies on stdio
    and on HTTP bound to a loopback address only; on any other bind it would
    be lent to every network caller who sends no Authorization header.
    """

    def __init__(
        self,
        env_token: str | None = None,
        *,
        stdio: bool = False,
        loopback: bool = False,
    ):
        self._stdio = stdio
        self._env_token = (env_token or None) if (stdio or loopback) else None
        self._process: dict[str, Any] = {}

    def slot(self, ctx: Any) -> TokenSlot | None:
        if self._stdio:
            return TokenSlot(self._process)
        connection = _issued_session_connection(ctx)
        if connection is None:
            return None
        return TokenSlot(connection.state)

    def resolve(self, ctx: Any) -> str | None:
        header = _bearer(getattr(ctx, "headers", None))
        if header:
            return header
        slot = self.slot(ctx)
        stored = slot.get() if slot is not None else None
        if stored:
            return stored
        return self._env_token


def is_loopback_host(host: str) -> bool:
    if host.strip().lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip().strip("[]")).is_loopback
    except ValueError:
        return False


def _issued_session_connection(ctx: Any) -> Connection | None:
    """The live connection behind a server-issued Streamable HTTP session.

    The session manager creates this connection with the session id it
    minted and only routes requests that carry that id to it. A client-sent
    `mcp-session-id` header is never read here.
    """
    try:
        session = ctx.request_context.session
    except (AttributeError, ValueError):
        return None
    connection = getattr(session, "_connection", None)
    if not isinstance(connection, Connection) or not connection.session_id:
        return None
    return connection


def _bearer(headers: Any) -> str | None:
    raw = _header(headers, "authorization")
    if not raw:
        return None
    scheme, _, value = raw.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


def _header(headers: Any, name: str) -> str | None:
    if not headers:
        return None
    getter = getattr(headers, "get", None)
    if getter is not None:
        direct = getter(name)
        if direct:
            return str(direct)
    try:
        pairs = list(headers.items())
    except Exception:
        return None
    wanted = name.lower()
    for key, value in pairs:
        if str(key).lower() == wanted and value:
            return str(value)
    return None
