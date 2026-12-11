"""Authorized writes of a sample's status.

Reviewed and Reported are the approved state (see ResultReviewGuard), so:

- A sample status write accepts only an active entry from the sample status list.
- Reviewed and Reported require ``result:review``.
- Reviewed is stored only while no active test on that sample is incomplete.

The sample's tests are locked FOR SHARE and then the sample FOR UPDATE, in
the same order ResultReviewGuard locks them. The status UPDATE itself carries
the "no incomplete test" condition, so the rule is decided on the rows that
exist when the status is written, not on an earlier read.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import and_, exists, select, update
from sqlalchemy.orm import Session

from app.core.security import get_user_permissions
from app.services.result_review_guard import (
    LOCKED_SAMPLE_STATUS_NAMES,
    SAMPLE_STATUS_LIST_NAMES,
)
from models.list import List as ListModel, ListEntry
from models.sample import Sample
from models.test import Test
from models.user import User

REVIEWED_SAMPLE_STATUS_NAME = "Reviewed"
TEST_STATUS_LIST_NAMES = ("Test Status", "test_status")
COMPLETE_TEST_STATUS_NAME = "Complete"


def resolve_sample_status(db: Session, status_id: uuid.UUID) -> ListEntry:
    """Return the active sample status entry, locked against rename or move."""
    entry = db.execute(
        select(ListEntry)
        .join(ListModel, ListEntry.list_id == ListModel.id)
        .where(
            ListEntry.id == status_id,
            ListEntry.active == True,  # noqa: E712
            ListModel.name.in_(SAMPLE_STATUS_LIST_NAMES),
        )
        .with_for_update(read=True, of=ListEntry)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid status ID: must be an active sample status",
        )
    return entry


def is_approval_status(entry: ListEntry) -> bool:
    return entry.name in LOCKED_SAMPLE_STATUS_NAMES


def authorize_sample_status(db: Session, user: User, entry: ListEntry) -> None:
    """Refuse an approval status unless the caller holds result:review."""
    if not is_approval_status(entry):
        return
    if "result:review" not in set(get_user_permissions(user, db)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Permission 'result:review' required to set sample status '{entry.name}'",
        )


def authorize_new_sample_status(db: Session, user: User, status_id: uuid.UUID) -> None:
    """Sample create: an approval status needs result:review like an update."""
    entry = db.execute(
        select(ListEntry).where(ListEntry.id == status_id)
    ).scalar_one_or_none()
    if entry is not None:
        authorize_sample_status(db, user, entry)


def _lock_tests_then_sample(db: Session, sample_id: uuid.UUID) -> Optional[Sample]:
    db.execute(
        select(Test.id)
        .where(Test.sample_id == sample_id)
        .order_by(Test.id)
        .with_for_update(read=True)
    ).all()
    return db.execute(
        select(Sample)
        .where(Sample.id == sample_id, Sample.active == True)  # noqa: E712
        .with_for_update(of=Sample)
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()


def lock_sample_for_status_write(
    db: Session,
    sample_id: uuid.UUID,
    expected_project_id: Optional[uuid.UUID],
) -> Sample:
    """Lock the sample's tests, then the sample, and confirm it is the one authorized.

    Call before any pending change to the sample is flushed: the locked row
    is reloaded over the session's copy.
    """
    sample = _lock_tests_then_sample(db, sample_id)
    if sample is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sample not found",
        )
    if sample.project_id != expected_project_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Sample changed project during the request; retry",
        )
    return sample


def _no_incomplete_active_test():
    complete_ids = (
        select(ListEntry.id)
        .join(ListModel, ListEntry.list_id == ListModel.id)
        .where(
            ListModel.name.in_(TEST_STATUS_LIST_NAMES),
            ListEntry.name == COMPLETE_TEST_STATUS_NAME,
        )
    )
    return ~exists(
        select(Test.id).where(
            Test.sample_id == Sample.id,
            Test.active == True,  # noqa: E712
            Test.status.notin_(complete_ids.scalar_subquery()),
        )
    )


def write_sample_status(
    db: Session,
    sample_id: uuid.UUID,
    entry: ListEntry,
    user_id: Optional[uuid.UUID],
) -> bool:
    """Store ``entry`` on the sample. False when Reviewed is refused by an incomplete test.

    Call after the entry is resolved and authorized and the sample is locked.
    """
    criteria = [Sample.id == sample_id, Sample.active == True]  # noqa: E712
    if entry.name == REVIEWED_SAMPLE_STATUS_NAME:
        criteria.append(_no_incomplete_active_test())
    result = db.execute(
        update(Sample)
        .where(and_(*criteria))
        .values(
            status=entry.id,
            modified_by=user_id,
            modified_at=datetime.now(timezone.utc),
        )
        .execution_options(synchronize_session=False)
    )
    return result.rowcount == 1


def set_reviewed_if_tests_complete(
    db: Session,
    sample_id: uuid.UUID,
    user_id: Optional[uuid.UUID],
) -> bool:
    """Review path: move the sample to Reviewed when no active test is incomplete."""
    reviewed = db.execute(
        select(ListEntry)
        .join(ListModel, ListEntry.list_id == ListModel.id)
        .where(
            ListModel.name.in_(SAMPLE_STATUS_LIST_NAMES),
            ListEntry.name == REVIEWED_SAMPLE_STATUS_NAME,
        )
        .order_by(ListEntry.created_at, ListEntry.id)
        .limit(1)
        .with_for_update(read=True, of=ListEntry)
    ).scalar_one_or_none()
    if reviewed is None:
        return False
    if _lock_tests_then_sample(db, sample_id) is None:
        return False
    return write_sample_status(db, sample_id, reviewed, user_id)
