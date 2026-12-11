"""Debug log routes must not be mounted unless DEBUG is explicitly on.

``GET /test-log`` and ``POST /test-login`` are registered on the API process
with no authentication dependency. ``GET /test-log`` appends a line to
``/tmp/backend-test.log`` and both routes write a banner to stderr. The
application never reads ``DEBUG``, so the production overlay value ``False``
leaves them mounted.

These tests expect the secure behavior. They fail while those routes are
still registered and still perform the writes. They pass when both routes are
absent unless ``DEBUG`` is one of ``1``, ``true``, ``yes``, or ``on`` in the
process that imported ``app.main``.

``HEAD /test-log``, ``POST /test-log``, and ``GET /test-login`` are not
covered. FastAPI's ``APIRoute`` keeps only the declared method, and Starlette's
``Route.handle`` answers any other method with 405 before the endpoint runs.
A live ``HEAD /test-log`` returned 405 and did not append the file or write
the debug banner.

``GET /health`` and ``GET /`` also write to stderr, and ``LoggingMiddleware``
logs every request method and path. Those are not these debug routes. The
Compose healthcheck calls ``/health``.

Run from ``backend`` with debug left off, which is how production sets it:

    DEBUG=False python -m pytest tests/test_unauthenticated_debug_log_dos.py -q
"""
from __future__ import annotations

import builtins
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Callable

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.route_table import iter_api_routes

DEBUG_LOG_PATH = "/tmp/backend-test.log"
FILE_LINE = "TEST ENDPOINT CALLED\n"
STDERR_LOG_BANNER = "TEST LOG ENDPOINT CALLED - IF YOU SEE THIS, LOGGING WORKS"
STDERR_LOGIN_BANNER = "TEST LOGIN ENDPOINT HIT"
EXPLICIT_DEBUG_VALUES = frozenset({"1", "true", "yes", "on"})
REPEATS = 5
DEBUG_PATHS = frozenset({"/test-log", "/test-login"})
# Captured before the fixture forces the production value, so the flag that
# was visible when ``app.main`` was imported is the one the route table used.
_DEBUG_WHEN_LOADED = os.getenv("DEBUG", "")


def _explicit_debug_enabled(value: str) -> bool:
    return value.strip().lower() in EXPLICIT_DEBUG_VALUES


@pytest.fixture(autouse=True)
def _production_debug_flag_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """The production overlay sets ``DEBUG`` to the string False.

    Import of ``app.main`` has already happened. Registration that ignored
    this flag still leaves the routes mounted, which is what these tests
    reject.
    """
    if _explicit_debug_enabled(_DEBUG_WHEN_LOADED):
        pytest.fail(
            "Collect this module with DEBUG unset or not an explicit on flag. "
            "The production overlay sets DEBUG to False. "
            "Run: DEBUG=False python -m pytest tests/test_unauthenticated_debug_log_dos.py"
        )
    monkeypatch.setenv("DEBUG", "False")


def _debug_routes() -> set[tuple[str, str]]:
    mounted: set[tuple[str, str]] = set()
    for path, route in iter_api_routes(app):
        if path not in DEBUG_PATHS:
            continue
        methods = route.methods or set()
        for method in methods:
            mounted.add((str(method).upper(), str(path)))
    return mounted


def _file_bytes() -> bytes:
    try:
        with builtins.open(DEBUG_LOG_PATH, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return b""


class _StderrBuffer:
    """Thread-visible stderr stand-in. The log routes write ``sys.stderr``."""

    def __init__(self) -> None:
        self.parts: list[str] = []

    def write(self, text: str) -> int:
        self.parts.append(text)
        return len(text)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False

    def text(self) -> str:
        return "".join(self.parts)


@contextmanager
def _capture_stderr_and_appends() -> Iterator[tuple[_StderrBuffer, list[tuple[str, str]]]]:
    """Record stderr writes and append-mode opens made while the client runs."""
    buffer = _StderrBuffer()
    appended: list[tuple[str, str]] = []
    previous_stderr = sys.stderr
    real_open = builtins.open

    def tracking_open(
        file: object,
        mode: str = "r",
        *args: object,
        **kwargs: object,
    ) -> object:
        mode_text = str(mode)
        if "a" in mode_text:
            appended.append((str(file), mode_text))
        return real_open(file, mode, *args, **kwargs)

    sys.stderr = buffer  # type: ignore[assignment]
    builtins.open = tracking_open  # type: ignore[assignment]
    try:
        yield buffer, appended
    finally:
        builtins.open = real_open
        sys.stderr = previous_stderr


def _call_without_credentials(method: str, path: str) -> list[object]:
    responses = []
    with TestClient(app) as client:
        sender: Callable[..., object] = getattr(client, method.lower())
        for _ in range(REPEATS):
            # No Authorization header and no session cookie.
            responses.append(sender(path))
    return responses


def _assert_inert(method: str, path: str, banners: tuple[str, ...]) -> None:
    before = _file_bytes()
    with _capture_stderr_and_appends() as (stderr, appended):
        responses = _call_without_credentials(method, path)
    after = _file_bytes()
    problems: list[str] = []
    grown = len(after) - len(before)
    if after != before:
        problems.append(
            f"{method} {path} changed {DEBUG_LOG_PATH} by {grown} bytes "
            f"across {REPEATS} unauthenticated calls "
            f"(one debug line is {len(FILE_LINE.encode())} bytes and nothing caps the file)"
        )
    debug_appends = [item for item in appended if item[0] == DEBUG_LOG_PATH]
    if debug_appends:
        problems.append(
            f"{method} {path} opened {DEBUG_LOG_PATH} for append "
            f"{len(debug_appends)} times without credentials"
        )
    captured = stderr.text()
    for banner in banners:
        if banner in captured:
            problems.append(
                f"{method} {path} wrote the debug banner to stderr "
                f"({captured.count(banner)} times)"
            )
    for response in responses:
        status = getattr(response, "status_code", None)
        if status != 404:
            body = getattr(response, "text", "")
            problems.append(
                f"{method} {path} returned {status} to an unauthenticated caller: {body}"
            )
    assert not problems, "\n".join(problems)


def test_debug_routes_are_not_mounted_when_debug_is_false() -> None:
    """Production leaves DEBUG false. The route table must not contain either path."""
    mounted = _debug_routes()
    assert mounted == set(), (
        "debug routes are mounted with DEBUG="
        f"{os.getenv('DEBUG')!r}: {sorted(mounted)}"
    )


def test_get_test_log_does_not_append_or_answer_when_debug_is_false() -> None:
    _assert_inert("GET", "/test-log", (STDERR_LOG_BANNER, FILE_LINE.strip()))


def test_post_test_login_does_not_log_or_answer_when_debug_is_false() -> None:
    _assert_inert("POST", "/test-login", (STDERR_LOGIN_BANNER,))
