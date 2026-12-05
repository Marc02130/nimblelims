"""Write guard for results on tests that may already be reviewed.

A test is reviewed when it has a review date or its sample is Reviewed or
Reported. Its results are the record the reviewer approved, so:

- Replacing an existing result requires ``result:update``.
- Any write to a reviewed test's results requires ``result:review``.
- An allowed write to a reviewed test clears the review date and moves the
  sample to Testing Complete in the same transaction.

The review state itself is a lock, so changing it also requires
``result:review``: setting or clearing a test's review date, moving a reviewed
test to another sample or any test onto a Reviewed or Reported sample, and
moving a sample into or out of Reviewed or Reported. Otherwise a caller could
drop the lock, write results, and put it back.

The test and sample rows are locked with SELECT ... FOR UPDATE and the review
state is read from those locked rows, so a review that commits concurrently
cannot slip between the check and the write.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Set

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import get_user_permissions
from models.list import List as ListModel, ListEntry
from models.sample import Sample
from models.test import Test
from models.user import User

SAMPLE_STATUS_LIST_NAMES = ("Sample Status", "sample_status")
LOCKED_SAMPLE_STATUS_NAMES = ("Reviewed", "Reported")
REOPENED_SAMPLE_STATUS_NAME = "Testing Complete"


class ResultReviewGuard:
    def __init__(self, db: Session, user: Optional[User]) -> None:
        self.db = db
        self.user = user
        self._permissions: Optional[Set[str]] = None
        self._locked_status_ids: Optional[Set[uuid.UUID]] = None
        self._reopened_status_id: Optional[uuid.UUID] = None

    def permissions(self) -> Set[str]:
        if self._permissions is None:
            self._permissions = (
                set(get_user_permissions(self.user, self.db)) if self.user else set()
            )
        return self._permissions

    def lock_tests(self, *criteria) -> Dict[uuid.UUID, Test]:
        """Lock the tests matching ``criteria`` and their samples.

        Returns the locked tests by id. Callers write through these objects.
        """
        tests = (
            self.db.execute(
                select(Test)
                .where(*criteria)
                .order_by(Test.id)
                .with_for_update(of=Test)
                .execution_options(populate_existing=True)
            )
            .scalars()
            .all()
        )
        sample_ids = sorted({t.sample_id for t in tests})
        if sample_ids:
            self.db.execute(
                select(Sample)
                .where(Sample.id.in_(sample_ids))
                .order_by(Sample.id)
                .with_for_update(of=Sample)
                .execution_options(populate_existing=True)
            ).scalars().all()
        return {t.id: t for t in tests}

    def lock_test(self, test_id: uuid.UUID, *, active_only: bool = True) -> Test:
        criteria = [Test.id == test_id]
        if active_only:
            criteria.append(Test.active == True)  # noqa: E712
        test = self.lock_tests(*criteria).get(test_id)
        if test is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Test not found",
            )
        return test

    def lock_sample(self, sample_id: uuid.UUID, *, active_only: bool = True) -> Optional[Sample]:
        """Lock one sample row. Callers check and write through the returned object."""
        criteria = [Sample.id == sample_id]
        if active_only:
            criteria.append(Sample.active == True)  # noqa: E712
        return (
            self.db.execute(
                select(Sample)
                .where(*criteria)
                .with_for_update(of=Sample)
                .execution_options(populate_existing=True)
            )
            .scalars()
            .first()
        )

    def is_locked_sample_status(self, status_id: Optional[uuid.UUID]) -> bool:
        return status_id is not None and status_id in self._locked_ids()

    def is_reviewed(self, test: Test) -> bool:
        if test.review_date is not None:
            return True
        return test.sample is not None and test.sample.status in self._locked_ids()

    def require_review(self, action: str) -> None:
        if "result:review" not in self.permissions():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission 'result:review' required to {action}",
            )

    def authorize_review_date(self, current: Optional[date], requested: Any) -> None:
        """Refuse a change to a test's review date without ``result:review``.

        Sending the value the test already has is not a change.
        """
        if _calendar_day(requested) == _calendar_day(current):
            return
        self.require_review("set or clear a test's review date")

    def authorize_sample_status(self, sample: Sample, new_status: Optional[uuid.UUID]) -> None:
        """Refuse moving a sample into or out of Reviewed or Reported.

        ``sample`` must be the locked row the caller writes through.
        """
        if new_status == sample.status:
            return
        if self.is_locked_sample_status(sample.status) or self.is_locked_sample_status(new_status):
            self.require_review("move a sample into or out of Reviewed or Reported")

    def authorize_test_move(self, test: Test, target: Sample) -> None:
        """Refuse moving a reviewed test, or moving a test onto a locked sample.

        ``test`` and ``target`` must be the locked rows the caller writes through.
        """
        if target.id == test.sample_id:
            return
        if self.is_reviewed(test) or self.is_locked_sample_status(target.status):
            self.require_review("move a test into or out of a reviewed sample")

    def authorize(self, test: Test, *, replacing: bool) -> None:
        """Refuse the write unless the caller may make it. Writes nothing."""
        perms = self.permissions()
        if replacing and "result:update" not in perms:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permission 'result:update' required to replace an existing result",
            )
        if self.is_reviewed(test) and "result:review" not in perms:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permission 'result:review' required to change results on a reviewed test",
            )

    def reopen(self, test: Test) -> None:
        """Clear the review on a test whose results are changing."""
        if not self.is_reviewed(test):
            return
        user_id = self.user.id if self.user else None
        now = datetime.now(timezone.utc)
        if test.review_date is not None:
            test.review_date = None
            test.modified_by = user_id
            test.modified_at = now
        sample = test.sample
        if sample is not None and sample.status in self._locked_ids():
            sample.status = self._reopened_id()
            sample.modified_by = user_id
            sample.modified_at = now

    def _sample_status_ids(self, names: Iterable[str]) -> List[uuid.UUID]:
        return list(
            self.db.execute(
                select(ListEntry.id)
                .join(ListModel, ListEntry.list_id == ListModel.id)
                .where(
                    ListModel.name.in_(SAMPLE_STATUS_LIST_NAMES),
                    ListEntry.name.in_(list(names)),
                )
                .order_by(ListEntry.created_at, ListEntry.id)
            ).scalars()
        )

    def _locked_ids(self) -> Set[uuid.UUID]:
        if self._locked_status_ids is None:
            self._locked_status_ids = set(
                self._sample_status_ids(LOCKED_SAMPLE_STATUS_NAMES)
            )
        return self._locked_status_ids

    def _reopened_id(self) -> uuid.UUID:
        if self._reopened_status_id is None:
            found = self._sample_status_ids([REOPENED_SAMPLE_STATUS_NAME])
            if not found:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Sample status '{REOPENED_SAMPLE_STATUS_NAME}' not found in database",
                )
            self._reopened_status_id = found[0]
        return self._reopened_status_id


def _calendar_day(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    return value
