"""S15: Postgres-backed login failure lockout.

Failures are counted per (normalized username, source address). A run of
failures from one source slows that source only, so an outsider cannot keep
the real user of a known username from signing in from elsewhere.
"""
from __future__ import annotations

import ipaddress
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Union

from fastapi import HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import (
    LOGIN_MAX_FAILURES,
    LOGIN_LOCKOUT_MINUTES,
    LOGIN_FAILURE_WINDOW_MINUTES,
    LOGIN_TRUSTED_PROXIES,
)

logger = logging.getLogger(__name__)

IPAddress = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]

SOURCE_MAX_LENGTH = 64

_TRUSTED_PROXY_NETWORKS = tuple(
    ipaddress.ip_network(entry, strict=False) for entry in LOGIN_TRUSTED_PROXIES
)


def _max_failures() -> int:
    return LOGIN_MAX_FAILURES


def _lockout_minutes() -> int:
    return LOGIN_LOCKOUT_MINUTES


def _window_minutes() -> int:
    return LOGIN_FAILURE_WINDOW_MINUTES


def normalize_username(username: str) -> str:
    return (username or "").strip().lower()


def _parse_ip(value: Optional[str]) -> Optional[IPAddress]:
    try:
        ip = ipaddress.ip_address((value or "").strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _is_trusted_proxy(ip: IPAddress) -> bool:
    return any(ip in network for network in _TRUSTED_PROXY_NETWORKS)


def _source_key(ip: IPAddress) -> str:
    # One IPv6 subscriber usually holds a whole /64; count it as one source.
    if isinstance(ip, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _forwarded_client(request: Request) -> Optional[IPAddress]:
    """Client address set by a trusted proxy, or None.

    X-Real-IP is overwritten by the frontend nginx. X-Forwarded-For is
    appended to, so only the entries right of the last trusted hop count.
    """
    real_ip = _parse_ip(request.headers.get("x-real-ip"))
    if real_ip is not None and not _is_trusted_proxy(real_ip):
        return real_ip
    chain = (request.headers.get("x-forwarded-for") or "").split(",")
    for entry in reversed(chain):
        hop = _parse_ip(entry)
        if hop is None:
            return None
        if not _is_trusted_proxy(hop):
            return hop
    return None


def login_source(request: Request) -> str:
    """Source address that login failures are counted against."""
    peer_host = request.client.host if request.client else ""
    peer = _parse_ip(peer_host)
    if peer is None:
        return (peer_host or "unknown")[:SOURCE_MAX_LENGTH]
    if _is_trusted_proxy(peer):
        forwarded = _forwarded_client(request)
        if forwarded is not None:
            return _source_key(forwarded)
    return _source_key(peer)


def _locked_response(locked_until: datetime, now: datetime) -> HTTPException:
    retry = max(int((locked_until - now).total_seconds()), 1)
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "code": "login_locked",
            "message": "Too many failed login attempts. Try again later.",
            "retry_after_seconds": retry,
        },
        headers={"Retry-After": str(retry)},
    )


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


class LoginThrottleService:
    def __init__(self, db: Session, source: Optional[str] = None) -> None:
        self.db = db
        self.source = source

    def _key(self, username: str) -> Optional[tuple[str, str]]:
        if self.source is None:
            raise ValueError("LoginThrottleService needs a source for per-source checks")
        key = normalize_username(username)
        if not key:
            return None
        return key, self.source[:SOURCE_MAX_LENGTH]

    def check_allowed(self, username: str) -> None:
        """Raise 429 if this username is currently locked for this source."""
        key = self._key(username)
        if key is None:
            return
        row = self.db.execute(
            text(
                """
                SELECT locked_until FROM login_throttle
                WHERE username_normalized = :u AND source_address = :s
                """
            ),
            {"u": key[0], "s": key[1]},
        ).first()
        if not row or row[0] is None:
            return
        locked_until = _as_utc(row[0])
        now = datetime.now(timezone.utc)
        if locked_until > now:
            raise _locked_response(locked_until, now)
        # Lock expired — clear so next failure starts a fresh window
        self.record_success(username)

    def record_failure(self, username: str) -> Optional[datetime]:
        """
        Increment failure count for this username and source; lock when the
        threshold is reached. Returns locked_until if newly locked.
        """
        key = self._key(username)
        if key is None:
            return None
        params = {"u": key[0], "s": key[1]}
        now = datetime.now(timezone.utc)
        max_f = _max_failures()
        window = timedelta(minutes=_window_minutes())
        lock_for = timedelta(minutes=_lockout_minutes())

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
            {**params, "now": now},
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
        window_started_at = _as_utc(window_started_at)

        if window_started_at and now - window_started_at > window:
            failure_count = 0
            window_started_at = now

        failure_count = int(failure_count or 0) + 1
        new_locked: Optional[datetime] = None
        if failure_count >= max_f:
            new_locked = now + lock_for
            failure_count = 0
            window_started_at = now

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
                "now": now,
            },
        )
        self.db.flush()
        if new_locked is not None:
            logger.warning(
                "Login locked for username %r from source %s until %s",
                key[0],
                key[1],
                new_locked.isoformat(),
            )
        return new_locked

    def record_success(self, username: str) -> None:
        """Clear failures for this username from this source only."""
        key = self._key(username)
        if key is None:
            return
        self.db.execute(
            text(
                """
                DELETE FROM login_throttle
                WHERE username_normalized = :u AND source_address = :s
                """
            ),
            {"u": key[0], "s": key[1]},
        )
        self.db.flush()

    def clear_username(self, username: str) -> None:
        """Clear failures for this username from every source (password reset)."""
        key = normalize_username(username)
        if not key:
            return
        self.db.execute(
            text("DELETE FROM login_throttle WHERE username_normalized = :u"),
            {"u": key},
        )
        self.db.flush()
