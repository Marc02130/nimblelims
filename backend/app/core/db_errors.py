"""Unique-constraint violations are a 409 with a plain reason, not a 500 (UAT 67481e9)."""
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

UNIQUE_VIOLATION = "23505"
LOCK_NOT_AVAILABLE = "55P03"
QUERY_CANCELED = "57014"

# A unique index can collide with a row RLS hides from the caller. This text
# must not name the column, the value, or the index, so the caller cannot tell
# which identifier another client holds.
RECORD_EXISTS = "That record already exists."
CONFLICTS_WITH_DATA = "The change conflicts with existing data."


def pgcode(exc: Exception) -> Optional[str]:
    return getattr(getattr(exc, "orig", None), "pgcode", None)


def is_lock_timeout(exc: Exception) -> bool:
    """lock_timeout expired while waiting for a row or table lock."""
    return pgcode(exc) == LOCK_NOT_AVAILABLE


def constraint_name(exc: IntegrityError) -> Optional[str]:
    diag = getattr(getattr(exc, "orig", None), "diag", None)
    return getattr(diag, "constraint_name", None)


def is_unique_violation(exc: IntegrityError) -> bool:
    return getattr(getattr(exc, "orig", None), "pgcode", None) == UNIQUE_VIOLATION


def unique_conflict(exc: IntegrityError) -> HTTPException:
    """409 for a unique violation, 400 for any other integrity error; neither names the constraint."""
    if is_unique_violation(exc):
        return HTTPException(status.HTTP_409_CONFLICT, RECORD_EXISTS)
    return HTTPException(status.HTTP_400_BAD_REQUEST, CONFLICTS_WITH_DATA)


def commit_or_409(db: Session, messages: dict[str, str], default: str = RECORD_EXISTS) -> None:
    """Commit; on a unique violation roll back and raise 409 with the message for that constraint."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if not is_unique_violation(exc):
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, messages.get(constraint_name(exc) or "", default)) from exc
