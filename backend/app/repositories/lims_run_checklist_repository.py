"""
Repositories for LimsRunChecklist and LimsRunChecklistStep.

Pure DB access — no HTTP exceptions, no business logic.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, contains_eager, selectinload

from models.flexible_experiment import LimsRun
from models.lims_run_checklist import LimsRunChecklist, LimsRunChecklistStep, LimsRunChecklistStepStatus


class LimsRunChecklistRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self,
        run_id: uuid.UUID,
        name: str,
        sort_order: int = 0,
        description: Optional[str] = None,
        created_by: Optional[uuid.UUID] = None,
    ) -> LimsRunChecklist:
        process = LimsRunChecklist(
            lims_run_id=run_id,
            name=name,
            description=description,
            sort_order=sort_order,
            created_by=created_by,
            modified_by=created_by,
        )
        self.db.add(process)
        return process

    def get_with_run(
        self, checklist_id: uuid.UUID, for_update: bool = False
    ) -> Optional[LimsRunChecklist]:
        """Checklist and its parent run from one statement.

        The inner join returns nothing when the run is hidden by lims_runs
        row-level security. ``for_update`` locks the checklist row until
        commit so it cannot move to another run before the write.
        """
        stmt = (
            select(LimsRunChecklist)
            .join(LimsRun, LimsRun.id == LimsRunChecklist.lims_run_id)
            .options(contains_eager(LimsRunChecklist.lims_run))
            .where(LimsRunChecklist.id == checklist_id)
        )
        if for_update:
            stmt = stmt.with_for_update(of=LimsRunChecklist).execution_options(
                populate_existing=True
            )
        return self.db.execute(stmt).unique().scalar_one_or_none()

    def list_for_run(self, run_id: uuid.UUID) -> List[LimsRunChecklist]:
        return (
            self.db.query(LimsRunChecklist)
            .options(selectinload(LimsRunChecklist.steps))
            .filter(LimsRunChecklist.lims_run_id == run_id)
            .order_by(LimsRunChecklist.sort_order)
            .all()
        )

    def delete(self, process: LimsRunChecklist) -> None:
        self.db.delete(process)


class LimsRunChecklistStepRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def create(
        self,
        checklist_id: uuid.UUID,
        name: str,
        sort_order: int = 0,
        description: Optional[str] = None,
        created_by: Optional[uuid.UUID] = None,
    ) -> LimsRunChecklistStep:
        step = LimsRunChecklistStep(
            checklist_id=checklist_id,
            name=name,
            description=description,
            sort_order=sort_order,
            created_by=created_by,
            modified_by=created_by,
        )
        self.db.add(step)
        return step

    def get_with_run(
        self, step_id: uuid.UUID, for_update: bool = False
    ) -> Optional[LimsRunChecklistStep]:
        """Step, its checklist, and the parent run from one statement.

        The inner joins return nothing when the checklist or run is hidden by
        row-level security. ``for_update`` locks the step row until commit so
        it cannot move to another checklist before the write.
        """
        stmt = (
            select(LimsRunChecklistStep)
            .join(LimsRunChecklist, LimsRunChecklist.id == LimsRunChecklistStep.checklist_id)
            .join(LimsRun, LimsRun.id == LimsRunChecklist.lims_run_id)
            .options(
                contains_eager(LimsRunChecklistStep.checklist).contains_eager(
                    LimsRunChecklist.lims_run
                )
            )
            .where(LimsRunChecklistStep.id == step_id)
        )
        if for_update:
            stmt = stmt.with_for_update(of=LimsRunChecklistStep).execution_options(
                populate_existing=True
            )
        return self.db.execute(stmt).unique().scalar_one_or_none()

    def list_for_process(self, checklist_id: uuid.UUID) -> List[LimsRunChecklistStep]:
        return (
            self.db.query(LimsRunChecklistStep)
            .filter(LimsRunChecklistStep.checklist_id == checklist_id)
            .order_by(LimsRunChecklistStep.sort_order)
            .all()
        )

    def update_status(
        self,
        step: LimsRunChecklistStep,
        new_status: LimsRunChecklistStepStatus,
        modified_by: Optional[uuid.UUID] = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        step.status = new_status
        step.modified_by = modified_by
        if new_status == LimsRunChecklistStepStatus.in_process:
            step.started_at = now
        elif new_status == LimsRunChecklistStepStatus.complete:
            step.completed_at = now
        elif new_status == LimsRunChecklistStepStatus.failed:
            step.failed_at = now

    def update_notes(
        self,
        step: LimsRunChecklistStep,
        notes: str,
        modified_by: Optional[uuid.UUID] = None,
    ) -> None:
        step.notes = notes
        step.modified_by = modified_by
