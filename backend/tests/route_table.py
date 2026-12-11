"""Walk the route table FastAPI keeps for included routers.

FastAPI 0.167 stores each ``include_router`` as an included-router entry on
``app.routes``. The ``APIRoute.path`` on that router is relative to the
include prefix, so a check against ``app.routes`` alone no longer sees
``/v1/...``.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import FastAPI
from fastapi.routing import APIRoute


def iter_api_routes(app: FastAPI) -> Iterator[tuple[str, APIRoute]]:
    """Yield ``(full_path, route)`` for every API route, including included routers."""

    def walk(routes: list, prefix: str) -> Iterator[tuple[str, APIRoute]]:
        for route in routes:
            original = getattr(route, "original_router", None)
            context = getattr(route, "include_context", None)
            if original is not None and context is not None:
                child = prefix + (getattr(context, "prefix", None) or "")
                yield from walk(original.routes, child)
                continue
            if isinstance(route, APIRoute):
                yield prefix + route.path, route

    yield from walk(list(app.routes), "")
