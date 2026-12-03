"""S15: Postgres-backed login failure lockout.

Failures and locks are keyed by (source address, normalized username). A
caller who has not proved the password can only lock that username for the
address they send from, never for other callers.
"""
from __future__ import annotations

import ipaddress
import logging
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional, Union

from fastapi import HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import (
    LOGIN_MAX_FAILURES,
    LOGIN_LOCKOUT_MINUTES,
    LOGIN_FAILURE_WINDOW_MINUTES,
    TRUSTED_PROXIES,
)

logger = logging.getLogger(__name__)

# login_throttle.source_address is String(64).
_MAX_SOURCE_LEN = 64

_IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


def _max_failures() -> int:
    return LOGIN_MAX_FAILURES


def _lockout_minutes() -> int:
    return LOGIN_LOCKOUT_MINUTES


def _window_minutes() -> int:
    return LOGIN_FAILURE_WINDOW_MINUTES


def _trusted_proxies() -> tuple[str, ...]:
    return TRUSTED_PROXIES


def normalize_username(username: str) -> str:
    return (username or "").strip().lower()


def _parse_ip(value: str) -> Optional[_IPAddress]:
    try:
        return ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None


def _resolve_host(host: str) -> set[_IPAddress]:
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return set()
    resolved: set[_IPAddress] = set()
    for info in infos:
        ip = _parse_ip(str(info[4][0]).split("%", 1)[0])
        if ip is not None:
            resolved.add(ip)
    return resolved


def _is_trusted_proxy(ip: _IPAddress) -> bool:
    """Entries are IP addresses, CIDR networks, or hostnames (resolved per call)."""
    for entry in _trusted_proxies():
        try:
            if ip in ipaddress.ip_network(entry, strict=False):
                return True
            continue
        except ValueError:
            pass
        if ip in _resolve_host(entry):
            return True
    return False


def client_source_address(request: Request) -> str:
    """Address of the caller, as far back as trusted proxies vouch for it.

    X-Forwarded-For is read only when the TCP peer is a trusted proxy, and
    only from the right, past hops that are themselves trusted proxies. The
    left part of the header is whatever the caller sent and is never used.
    """
    peer = request.client.host if request.client else ""
    peer_ip = _parse_ip(peer)
    if peer_ip is None:
        return peer[:_MAX_SOURCE_LEN]
    if not _is_trusted_proxy(peer_ip):
        return str(peer_ip)

    hops = [
        hop.strip()
        for value in request.headers.getlist("x-forwarded-for")
        for hop in value.split(",")
    ]
    source = peer_ip
    for hop in reversed(hops):
        hop_ip = _parse_ip(hop)
        if hop_ip is None:
            break
        source = hop_ip
        if not _is_trusted_proxy(hop_ip):
            break
    return str(source)


@dataclass(frozen=True)
class LoginAttemptKey:
    """One throttle row: who is asking (source) for which account (username)."""

    username: str
    source: str

    @classmethod
    def for_request(cls, request: Request, username: str) -> "LoginAttemptKey":
        return cls(
            username=normalize_username(username),
            source=client_source_address(request),
        )


class LoginThrottleService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def check_allowed(self, key: LoginAttemptKey) -> None:
        """Raise 429 if this source is currently locked for this username."""
        if not key.username:
            return
        row = self.db.execute(
            text(
                """
                SELECT locked_until FROM login_throttle
                WHERE username_normalized = :u AND source_address = :s
                """
            ),
            {"u": key.username, "s": key.source},
        ).first()
        if not row or row[0] is None:
            return
        locked_until = row[0]
        if locked_until.tzinfo is None:
            locked_until = locked_until.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if locked_until > now:
            retry = int((locked_until - now).total_seconds())
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "login_locked",
                    "message": "Too many failed login attempts. Try again later.",
                    "retry_after_seconds": max(retry, 1),
                },
                headers={"Retry-After": str(max(retry, 1))},
            )
        # Lock expired — clear so next failure starts a fresh window
        self.record_success(key)

    def record_failure(self, key: LoginAttemptKey) -> Optional[datetime]:
        """
        Increment failure count; lock when threshold reached.
        Returns locked_until if newly locked.
        """
        if not key.username:
            return None
        now = datetime.now(timezone.utc)
        max_f = _max_failures()
        window = timedelta(minutes=_window_minutes())
        lock_for = timedelta(minutes=_lockout_minutes())
        params = {"u": key.username, "s": key.source, "now": now}

        self.db.execute(
            text(
                """
                INSERT INTO login_throttle (
                    username_normalized, source_address, failure_count,
                    window_started_at, locked_until, updated_at
                ) VALUES (:u, :s, 0, :now, NULL, :now)
                ON CONFLICT (username_normalized, source_address) DO NOTHING
                """
            ),
            params,
        )
        failure_count, window_started_at = self.db.execute(
            text(
                """
                SELECT failure_count, window_started_at
                FROM login_throttle
                WHERE username_normalized = :u AND source_address = :s
                FOR UPDATE
                """
            ),
            params,
        ).one()

        if window_started_at and window_started_at.tzinfo is None:
            window_started_at = window_started_at.replace(tzinfo=timezone.utc)

        if window_started_at and now - window_started_at > window:
            failure_count = 0
            window_started_at = now

        failure_count = int(failure_count or 0) + 1
        new_locked: Optional[datetime] = None
        if failure_count >= max_f:
            new_locked = now + lock_for
            failure_count = 0
            window_started_at = now
            logger.warning(
                "Login locked for username %s from source %s until %s",
                key.username,
                key.source,
                new_locked.isoformat(),
            )

        self.db.execute(
            text(
                """
                UPDATE login_throttle SET
                    failure_count = :fc,
                    window_started_at = :ws,
                    locked_until = :lu,
                    updated_at = :now
                WHERE username_normalized = :u AND source_address = :s
                """
            ),
            {
                **params,
                "fc": failure_count,
                "ws": window_started_at or now,
                "lu": new_locked,
            },
        )
        self.db.flush()
        return new_locked

    def record_success(self, key: LoginAttemptKey) -> None:
        """Clear failures for this source only. Other sources keep their locks."""
        if not key.username:
            return
        self.db.execute(
            text(
                "DELETE FROM login_throttle "
                "WHERE username_normalized = :u AND source_address = :s"
            ),
            {"u": key.username, "s": key.source},
        )
        self.db.flush()

    def clear_username(self, username: str) -> None:
        """Clear failures and locks for a username from every source."""
        key = normalize_username(username)
        if not key:
            return
        self.db.execute(
            text("DELETE FROM login_throttle WHERE username_normalized = :u"),
            {"u": key},
        )
        self.db.flush()
