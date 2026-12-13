"""Failed sign-in must not reveal which usernames exist.

POST /auth/login answers unknown usernames, inactive accounts, non-bcrypt
stored hashes, and wrong passwords with the same 401. Each of those attempts
has to spend a real bcrypt comparison before that answer. A path that returns
without one is faster, and one attempt is enough to tell a real account from
a miss. Lockout starts only after repeated failures, so these probes stay
under it.

These assertions fail while that gap exists and pass once every failed
sign-in does a full-cost bcrypt comparison.

Not covered here, because they are not the same unauthenticated username
oracle:

- POST /auth/change-password compares the signed-in user's own hash.
- POST /auth/password-reset/confirm compares a hash only after a reset token
  resolves to a user.
- POST /auth/password-reset queues its lookup after the response is sent.
- POST /auth/verify-email always uses one response and does not run bcrypt.
- The login branch that runs only when the users table is empty returns a
  different detail and is not a username probe.
- The MCP login tool and the /api/ proxy both forward to this same route.
"""
from __future__ import annotations

import hashlib
import statistics
import time

import bcrypt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.dev_passwords import SEED_LOCKED
from app.services.login_throttle import _max_failures
from models.user import User

# Placeholders. Neither string is a credential for an account under test.
_SUBMITTED = "not-the-password"
_UNRELATED = b"unrelated-placeholder-value"

_FAILURE = {"detail": "Incorrect username or password"}
_ATTEMPTS = 3
_BASELINE_SAMPLES = 3
# Half a real check leaves room for timer noise and still rejects a path
# that skips bcrypt or bails out of an invalid hash before the slow work.
_COST_FRACTION = 0.5
# Failed attempts must sit in one band. A missing comparison is far below this.
_PARITY_FRACTION = 0.4


def _median(samples: list[float]) -> float:
    return statistics.median(samples)


def _bcrypt_baseline(stored_hash: str) -> float:
    """Wall time of the real bcrypt comparison at the hash's own cost."""
    encoded = stored_hash.encode("utf-8")
    password = _SUBMITTED.encode("utf-8")
    samples: list[float] = []
    for _ in range(_BASELINE_SAMPLES):
        started = time.perf_counter()
        bcrypt.checkpw(password, encoded)
        samples.append(time.perf_counter() - started)
    return _median(samples)


def _add_user(
    db: Session,
    template: User,
    username: str,
    password_hash: str,
    *,
    active: bool,
) -> User:
    row = User(
        name=username,
        username=username,
        email=f"{username}@timing.example",
        password_hash=password_hash,
        role_id=template.role_id,
        client_id=template.client_id,
        active=active,
        must_change_password=False,
    )
    db.add(row)
    db.commit()
    return row


def _legacy_sha256() -> str:
    digest = hashlib.sha256(_UNRELATED).hexdigest()
    submitted = hashlib.sha256(_SUBMITTED.encode("utf-8")).hexdigest()
    assert digest != submitted
    assert len(digest) == 64
    return digest


class _CheckpwCounter:
    """Count bcrypt.checkpw calls while still running the real comparison."""

    def __init__(self) -> None:
        self.calls = 0
        self._real = bcrypt.checkpw

    def __call__(self, password: bytes, hashed_password: bytes) -> bool:
        self.calls += 1
        return self._real(password, hashed_password)

    def reset(self) -> None:
        self.calls = 0


def _failed_login(
    client: TestClient,
    username: str,
    counter: _CheckpwCounter,
) -> tuple[float, int, object, int]:
    counter.reset()
    started = time.perf_counter()
    response = client.post(
        "/auth/login",
        json={"username": username, "password": _SUBMITTED},
    )
    elapsed = time.perf_counter() - started
    return (
        elapsed,
        response.status_code,
        response.json(),
        response.headers.get("www-authenticate"),
        counter.calls,
    )


def test_failed_login_timing_does_not_reveal_usernames(
    client: TestClient,
    db_session: Session,
    test_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One failed sign-in must not be faster for a missing or non-bcrypt user.

    The floor is half the wall time of bcrypt.checkpw on the stored hash, so
    the assertion tracks the cost embedded in that hash. A later change that
    only looks the same from the response body still fails this test.
    """
    assert _max_failures() > _ATTEMPTS

    # One unmeasured request pays for process warmup. It uses its own
    # username, so it does not consume the lockout budget of the probes.
    client.post(
        "/auth/login",
        json={"username": "warmup-timing-user", "password": _SUBMITTED},
    )

    stored = test_user.password_hash
    assert stored.startswith("$2b$")
    baseline = _bcrypt_baseline(stored)
    # Cost 12 is the gensalt default. This only rejects a baseline that did
    # not actually run that work; the floor below scales with the measurement.
    assert baseline > 0.02, baseline
    floor = baseline * _COST_FRACTION

    inactive = _add_user(
        db_session,
        test_user,
        "timing-inactive",
        stored,
        active=False,
    )
    legacy = _add_user(
        db_session,
        test_user,
        "timing-legacy-sha256",
        _legacy_sha256(),
        active=True,
    )
    locked = _add_user(
        db_session,
        test_user,
        "timing-seed-locked",
        SEED_LOCKED,
        active=True,
    )
    empty_hash = _add_user(
        db_session,
        test_user,
        "timing-empty-hash",
        "",
        active=True,
    )
    malformed = _add_user(
        db_session,
        test_user,
        "timing-malformed-bcrypt",
        "$2b$12$invalid-salt-value",
        active=True,
    )

    counter = _CheckpwCounter()
    monkeypatch.setattr(bcrypt, "checkpw", counter)

    probes = (
        ("wrong_password", test_user.username),
        ("unknown_username", "timing-unknown-user"),
        ("inactive_bcrypt", inactive.username),
        ("legacy_sha256", legacy.username),
        ("seed_locked", locked.username),
        ("empty_hash", empty_hash.username),
        ("malformed_bcrypt", malformed.username),
    )

    medians: dict[str, float] = {}
    problems: list[str] = []
    for label, username in probes:
        samples: list[float] = []
        call_counts: list[int] = []
        for _ in range(_ATTEMPTS):
            elapsed, status, body, authenticate, calls = _failed_login(
                client, username, counter
            )
            samples.append(elapsed)
            call_counts.append(calls)
            if status != 401 or body != _FAILURE or authenticate != "Bearer":
                problems.append(
                    f"{label} returned {status} {body!r} www-authenticate="
                    f"{authenticate!r}, expected 401 {_FAILURE!r} Bearer"
                )
        elapsed = _median(samples)
        medians[label] = elapsed
        calls = min(call_counts)
        if calls < 1 or elapsed < floor:
            problems.append(
                f"{label} median {elapsed:.3f}s with min bcrypt.checkpw calls "
                f"{calls} (floor {floor:.3f}s, bcrypt baseline {baseline:.3f}s, "
                f"samples {[round(s, 3) for s in samples]})"
            )

    assert not problems, (
        "Failed sign-in revealed which accounts exist:\n" + "\n".join(problems)
    )

    fastest = min(medians.values())
    slowest = max(medians.values())
    assert fastest >= slowest * _PARITY_FRACTION, (
        f"Failed sign-in times are split into fast and slow buckets: {medians} "
        f"(fastest {fastest:.3f}s, slowest {slowest:.3f}s, "
        f"bcrypt baseline {baseline:.3f}s)"
    )
