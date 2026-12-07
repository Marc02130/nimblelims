"""Request body size cap for the API process.

The frontend proxy refuses bodies over ``client_max_body_size 10m``
(``frontend/nginx.conf``). The backend port is also published directly, so
the API process enforces the same ceiling itself, before the body is read.
"""
from __future__ import annotations

import json
from typing import Optional

from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_REQUEST_BODY_BYTES = 10 * 1024 * 1024


def _declared_length(scope: Scope) -> Optional[int]:
    """Largest valid Content-Length header, or None when there is none."""
    declared: Optional[int] = None
    for name, value in scope.get("headers") or []:
        if name.lower() != b"content-length":
            continue
        try:
            length = int(value)
        except ValueError:
            continue
        if length >= 0 and (declared is None or length > declared):
            declared = length
    return declared


def _too_large_detail(scope: Scope, max_bytes: int) -> dict:
    # Upload routes already answer an oversized file with ``upload_too_large``
    # (app/core/uploads.py); keep that code when the whole body is over the cap.
    content_type = b""
    for name, value in scope.get("headers") or []:
        if name.lower() == b"content-type":
            content_type = value.lower()
            break
    if content_type.startswith(b"multipart/"):
        return {
            "code": "upload_too_large",
            "message": f"Upload exceeds {max_bytes} bytes",
            "max_bytes": max_bytes,
        }
    return {
        "code": "request_too_large",
        "message": f"Request body exceeds {max_bytes} bytes",
        "max_bytes": max_bytes,
    }


async def _send_too_large(send: Send, detail: dict) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


class RequestBodyLimitMiddleware:
    """Refuse any HTTP request body larger than ``max_body_bytes`` with 413.

    A declared Content-Length over the cap is refused before any body is
    read. Otherwise bytes are counted as the app receives them, so chunked
    bodies are refused as soon as they pass the cap. Once refused, the app
    sees a disconnect and nothing it sends reaches the client.
    """

    def __init__(self, app: ASGIApp, max_body_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_bytes = self.max_body_bytes
        declared = _declared_length(scope)
        if declared is not None and declared > max_bytes:
            await _send_too_large(send, _too_large_detail(scope, max_bytes))
            return

        received = 0
        cut_off = False
        response_started = False
        replaced = False

        async def limited_receive() -> Message:
            nonlocal received, cut_off, replaced
            if cut_off:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] != "http.request":
                return message
            received += len(message.get("body", b""))
            if received <= max_bytes:
                return message
            cut_off = True
            if not response_started:
                replaced = True
                await _send_too_large(send, _too_large_detail(scope, max_bytes))
            return {"type": "http.disconnect"}

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if replaced:
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        await self.app(scope, limited_receive, guarded_send)
