"""
LimsRunService — business logic for lims_runs lifecycle.

Standard lifecycle (lifecycle_type='standard'):
    draft → running       (PATCH /start)
    running → complete    (PATCH /review)   [labeled "Ready for Review" in UI]
    complete → published  (PATCH /complete) [requires experiment:publish]
    any non-terminal → canceled  (PATCH /cancel) [only before any import row]
    any non-terminal → failed    (POST /fail, reason required)

CRO lifecycle (lifecycle_type='cro'):
    draft → ordered              (PATCH /order)
    ordered → running            (PATCH /start)
    running → results_received   (PATCH /results-received)
    results_received → complete  (PATCH /review)
    complete → published         (PATCH /complete) [requires experiment:publish]
    any non-terminal → canceled  (PATCH /cancel) [only before any import row]
    any non-terminal → failed    (POST /fail, reason required)

Data import is allowed when status is 'running' OR 'results_received'.
Worklist export and data import are also handled here.
"""
from __future__ import annotations

import csv
import io
import logging
import uuid
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.csv_cells import numeric_cell, text_cell
from app.core.db_errors import LOCK_NOT_AVAILABLE, QUERY_CANCELED, pgcode
from app.repositories.flexible_experiment_repository import (
    LimsRunDataRepository,
    LimsRunRepository,
    RobotWorklistConfigRepository,
)
from app.schemas.flexible_experiment import (
    LimsRunCreate,
    LimsRunUpdate,
    LimsRunDataRow,
    ImportDataResponse,
    LimsRunDataRead,
)
from app.schemas.data_parser import ImportFileResponse, LimsRunImportRead, UnmatchedImportRow
from app.services.import_sample_link import cohort_sample_ids, link_rows
from app.services.run_failure import has_imported_data
from app.services.data_parser_service import DataParserService
from app.services.instrument_data_service import InstrumentDataService
from models.flexible_experiment import (
    LimsRun,
    LimsRunStatus,
    LimsRunData,
    LimsRunImport,
    LimsRunTypeSubstitution,
    VALID_TRANSITIONS,
    LIFECYCLE_TRANSITIONS,
)
from models.user import User


class LimsRunService:
    """
    Business logic for lims_runs.

    Data import: only allowed when run.status == 'running'.
    Status transitions: validated against VALID_TRANSITIONS.
    Publish transition: caller must verify experiment:publish permission before calling
    transition_to_published() — the service does not check permissions internally.
    mandatory_review enforcement: service layer blocks worklist export if
    template.template_definition['mandatory_review_count'] > 0.
    """

    def __init__(self, db: Session, current_user: Optional[User] = None) -> None:
        self.db = db
        self.current_user = current_user
        self.run_repo = LimsRunRepository(db)
        self.data_repo = LimsRunDataRepository(db)
        self.worklist_repo = RobotWorklistConfigRepository(db)
        self.data_parser_svc = DataParserService(db, current_user=current_user)

    def _user_id(self) -> Optional[uuid.UUID]:
        return self.current_user.id if self.current_user else None

    def _commit_refresh(self, *objects) -> None:
        self.db.flush()
        for obj in objects:
            if obj is not None:
                self.db.refresh(obj)
        self.db.commit()

    # ---------- CRUD ----------

    def create_run(self, data: LimsRunCreate) -> LimsRun:
        # Unique per owning client (uq_lims_runs_name_client). Row-level security
        # limits this lookup to runs the caller may read.
        if self.run_repo.get_by_name(data.name):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"LIMS run '{data.name}' already exists",
            )
        if not data.analysis_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="analysis_id is required on every LIMS run",
            )
        self._require_analysis(data.analysis_id)
        if data.experiment_template_id:
            from models.experiment import ExperimentTemplate
            from app.services.instrument_slots import require_typed_run_import

            template = (
                self.db.query(ExperimentTemplate)
                .filter(ExperimentTemplate.id == data.experiment_template_id)
                .first()
            )
            if template is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Experiment template not found",
                )
            self._require_active_template(template)
            require_typed_run_import(template.template_definition)
        run = self.run_repo.create(
            name=data.name,
            experiment_template_id=data.experiment_template_id,
            description=data.description,
            created_by=self._user_id(),
            analysis_id=data.analysis_id,
        )
        self._commit_refresh(run)
        return run

    def _require_active_template(self, template) -> None:
        if getattr(template, "active", True) is True:
            return
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "template_inactive",
                "message": "This experiment template is inactive and cannot start a run.",
            },
        )

    def _require_analysis(self, analysis_id: uuid.UUID) -> None:
        from models.analysis import Analysis
        exists = self.db.query(Analysis.id).filter(
            Analysis.id == analysis_id,
            Analysis.active == True,  # noqa: E712
        ).first()
        if not exists:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Analysis {analysis_id} not found or inactive",
            )

    def update_run(self, run_id: uuid.UUID, data: LimsRunUpdate) -> LimsRun:
        run = self._get_run_for_update(run_id)
        if getattr(data, "instrument_type_id", None) is not None:
            from app.services.instrument_slots import RUN_TYPE_LOCKED

            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": RUN_TYPE_LOCKED,
                    "message": (
                        "The run instrument type is locked. "
                        "Use POST /v1/lims-runs/{id}/substitute-instrument-type."
                    ),
                },
            )
        kwargs: dict = {"modified_by": self._user_id()}
        if data.name is not None:
            other = self.run_repo.get_by_name(data.name)
            if other and other.id != run_id:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"LIMS run '{data.name}' already exists",
                )
            kwargs["name"] = data.name
        if data.description is not None:
            kwargs["description"] = data.description
        if data.analysis_id is not None:
            self._require_analysis(data.analysis_id)
            kwargs["analysis_id"] = data.analysis_id
        self.run_repo.update_fields(run, **kwargs)
        self._commit_refresh(run)
        return run

    def get_run(self, run_id: uuid.UUID) -> LimsRun:
        run = self.run_repo.get_by_id(run_id)
        if not run:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LIMS run not found")
        return run

    def _get_run_for_update(self, run_id: uuid.UUID) -> LimsRun:
        """Row-lock the run until commit so status changes and imports serialize.

        populate_existing() refreshes a run already in the session, so callers
        see the status committed by whoever held the lock before them.

        FOR NO KEY UPDATE (key_share) still conflicts with itself and with
        UPDATE, so these paths serialize. It does not block the KEY SHARE lock
        a foreign key check takes, so rows that reference the run (reagent
        uses, a rerun's replaces_run_id) can be inserted meanwhile. lims_runs.id
        is never updated, so nothing needs the stronger lock.

        A wait that hits lock_timeout (55P03), or statement_timeout (57014)
        when lock_timeout is disabled, is a 409 ``run_busy``.
        """
        try:
            run = self.db.execute(
                select(LimsRun)
                .where(LimsRun.id == run_id)
                .with_for_update(of=LimsRun, key_share=True)
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()
        except OperationalError as exc:
            if pgcode(exc) not in (LOCK_NOT_AVAILABLE, QUERY_CANCELED):
                raise
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "run_busy",
                    "message": (
                        "Another change to this run is in progress. "
                        "Wait for it to finish, then try again."
                    ),
                },
            ) from exc
        if not run:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LIMS run not found")
        return run

    def list_runs(
        self,
        template_id: Optional[uuid.UUID] = None,
        status: Optional[LimsRunStatus] = None,
        mine: bool = False,
        page: int = 1,
        size: int = 10,
    ) -> Tuple[List[LimsRun], int]:
        created_by = self._user_id() if mine else None
        return self.run_repo.list(
            template_id=template_id,
            status=status,
            created_by=created_by,
            page=page,
            size=size,
        )

    # ---------- Status transitions ----------

    def _lifecycle_transitions(self, run: LimsRun) -> dict:
        """Return the correct transitions dict based on the template's lifecycle_type."""
        lifecycle = getattr(run.experiment_template, "lifecycle_type", "standard") or "standard"
        return LIFECYCLE_TRANSITIONS.get(lifecycle, VALID_TRANSITIONS)

    def _assert_can_transition(self, run: LimsRun, new_status: LimsRunStatus) -> None:
        current = LimsRunStatus(run.status)
        transitions = self._lifecycle_transitions(run)
        if new_status not in transitions.get(current, set()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot transition from '{current.value}' to '{new_status.value}'",
            )

    def _write_status(self, run: LimsRun, new_status: LimsRunStatus) -> None:
        """The only status write. update_status locks and checks the transition."""
        try:
            self.run_repo.update_status(run, new_status, self._user_id())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except OperationalError as exc:
            if pgcode(exc) not in (LOCK_NOT_AVAILABLE, QUERY_CANCELED):
                raise
            self.db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "run_busy",
                    "message": (
                        "Another change to this run is in progress. "
                        "Wait for it to finish, then try again."
                    ),
                },
            ) from exc

    def _transition(self, run: LimsRun, new_status: LimsRunStatus) -> LimsRun:
        self._assert_can_transition(run, new_status)
        self._write_status(run, new_status)
        self._commit_refresh(run)
        return run

    def order_run(self, run_id: uuid.UUID) -> LimsRun:
        """draft → ordered (CRO lifecycle only)"""
        run = self._get_run_for_update(run_id)
        return self._transition(run, LimsRunStatus.ordered)

    def start_run(
        self,
        run_id: uuid.UUID,
        *,
        sample_ids: Optional[List[uuid.UUID]] = None,
        instrument_type_id: Optional[uuid.UUID] = None,
        acknowledge_no_analysis: bool = False,  # ignored; analysis always required
    ) -> LimsRun:
        """
        draft → running (standard) or ordered → running (CRO).
        Requires analysis_id. Locks sample cohort at start (queue / scan).
        """
        run = self._get_run_for_update(run_id)
        if run.analysis_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "analysis_required",
                    "message": "analysis_id is required before starting a run.",
                },
            )

        existing_cohort = dict(run.cohort or {})
        existing_ids = existing_cohort.get("sample_ids") or []
        locked = bool(existing_cohort.get("locked_at"))

        if sample_ids is not None:
            # Deduplicate preserving order
            seen = set()
            ids: List[str] = []
            for sid in sample_ids:
                s = str(sid)
                if s not in seen:
                    seen.add(s)
                    ids.append(s)
            if not ids:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="At least one sample_id is required for the run cohort",
                )
            if locked and set(ids) != set(str(x) for x in existing_ids):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        "LIMS run cohort is locked. "
                        "Cancel and create a new run to change samples."
                    ),
                )
            from datetime import datetime, timezone
            from app.services.sample_access import require_accessible_sample

            for sid in sample_ids:
                # S7: accessible under current session (RLS / project), not mere existence
                require_accessible_sample(self.db, sid)
            self._assert_process_step_accepts_types(run, sample_ids)
            run.cohort = {
                "sample_ids": ids,
                "locked_at": datetime.now(timezone.utc).isoformat(),
            }
            run.modified_by = self._user_id()
            self.db.flush()
        elif not existing_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "cohort_required",
                    "message": (
                        "Select samples for the run cohort before start "
                        "(scan plate/tube or choose from queue)."
                    ),
                },
            )
        elif not locked:
            from datetime import datetime, timezone
            existing_uuids = [
                sid if isinstance(sid, uuid.UUID) else uuid.UUID(str(sid))
                for sid in existing_ids
            ]
            self._assert_process_step_accepts_types(run, existing_uuids)
            run.cohort = {
                "sample_ids": list(existing_ids),
                "locked_at": datetime.now(timezone.utc).isoformat(),
            }
            run.modified_by = self._user_id()
            self.db.flush()

        self._apply_start_instrument_type(run, instrument_type_id=instrument_type_id)
        self._mint_tests_at_start(run)
        return self._transition(run, LimsRunStatus.running)

    def _apply_start_instrument_type(
        self,
        run: LimsRun,
        *,
        instrument_type_id: Optional[uuid.UUID] = None,
    ) -> None:
        """Snapshot the run type at start. Template copies the run_import slot."""
        from app.services.instrument_slots import (
            RUN_TYPE_REQUIRED,
            require_active_instrument_type,
            require_typed_run_import,
        )

        if run.experiment_template_id:
            template = run.experiment_template
            if template is None:
                from models.experiment import ExperimentTemplate

                template = (
                    self.db.query(ExperimentTemplate)
                    .filter(ExperimentTemplate.id == run.experiment_template_id)
                    .first()
                )
            if template is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Experiment template not found",
                )
            self._require_active_template(template)
            run.instrument_type_id = require_typed_run_import(template.template_definition)
            run.modified_by = self._user_id()
            self.db.flush()
            return
        if instrument_type_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": RUN_TYPE_REQUIRED,
                    "message": (
                        "An ad hoc LIMS run must send instrument_type_id at start."
                    ),
                },
            )
        require_active_instrument_type(self.db, instrument_type_id)
        run.instrument_type_id = instrument_type_id
        run.modified_by = self._user_id()
        self.db.flush()

    def substitute_instrument_type(
        self,
        run_id: uuid.UUID,
        *,
        instrument_type_id: uuid.UUID,
        reason: Optional[str],
    ) -> LimsRun:
        """Person running the experiment may substitute the type on this run.

        Ownership is ``lims_runs.created_by`` (the run). LIMS runs have no
        ``experiment_id`` and no ``started_by``. The person who created the
        run may substitute, whether Lab Technician or Lab Manager.
        Administrator and Lab Manager may also substitute any non-terminal run.
        """
        from app.services.instrument_slots import (
            RUN_TERMINAL,
            require_active_instrument_type,
        )

        run = self._get_run_for_update(run_id)
        terminal = {
            LimsRunStatus.published,
            LimsRunStatus.failed,
            LimsRunStatus.canceled,
        }
        if run.status in terminal:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": RUN_TERMINAL,
                    "message": "A terminal run cannot change its instrument type.",
                },
            )
        role = getattr(getattr(self.current_user, "role", None), "name", None)
        if role not in ("Administrator", "Lab Manager"):
            if run.created_by != self._user_id():
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "substitute_not_own_run",
                        "message": (
                            "Only the person who created this run "
                            "(lims_runs.created_by) can substitute its type, "
                            "unless they are an Administrator or Lab Manager."
                        ),
                    },
                )
        require_active_instrument_type(self.db, instrument_type_id)
        from app.core.required_reason import REASON_MAX, require_reason

        reason = require_reason(
            reason,
            code="substitute_reason_required",
            message="A reason is required to substitute the instrument type.",
            max_length=REASON_MAX,
        )
        previous = run.instrument_type_id
        run.instrument_type_id = instrument_type_id
        run.modified_by = self._user_id()
        self.db.add(
            LimsRunTypeSubstitution(
                lims_run_id=run.id,
                from_instrument_type_id=previous,
                to_instrument_type_id=instrument_type_id,
                reason=reason,
                created_by=self._user_id(),
            )
        )
        self._commit_refresh(run)
        return run

    def _mint_tests_at_start(self, run: LimsRun) -> None:
        """WO-7: insert Test if missing; snapshot asked-for params and freeze.

        Each Test belongs to one LIMS run. Start also creates the run's
        result-entry rows (calculations S6).
        """
        from app.core.lab_time import current_lab_day
        from models.analysis import Analysis
        from models.list import List, ListEntry
        from models.sample import Sample
        from models.test import Test

        cohort = dict(run.cohort or {})
        raw_ids = cohort.get("sample_ids") or []
        sample_ids = []
        for sid in raw_ids:
            sample_ids.append(sid if isinstance(sid, uuid.UUID) else uuid.UUID(str(sid)))
        if not sample_ids or run.analysis_id is None:
            return

        status_row = (
            self.db.query(ListEntry)
            .join(List, ListEntry.list_id == List.id)
            .filter(
                List.name.in_(("Test Status", "test_status")),
                ListEntry.name.in_(("Assigned/Pending", "In Process", "Pending")),
            )
            .first()
        )
        if not status_row:
            status_row = (
                self.db.query(ListEntry)
                .filter(
                    ListEntry.name.in_(("Assigned/Pending", "In Process", "Pending"))
                )
                .first()
            )
        if not status_row:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Test status 'Assigned/Pending' not found",
            )

        from models.result import Result

        analysis = self.db.query(Analysis).filter(Analysis.id == run.analysis_id).first()
        for sid in sample_ids:
            params = self._asked_for_params_snapshot(run, sid)
            # One Test per run (CALC-REQ-49): reuse this run's Test, else claim
            # an unclaimed Test that has no results, else mint a new one.
            same_slot = (
                Test.sample_id == sid,
                Test.analysis_id == run.analysis_id,
                Test.active == True,  # noqa: E712
            )
            test = (
                self.db.query(Test)
                .filter(*same_slot, Test.lims_run_id == run.id)
                .first()
            )
            if test is None:
                unclaimed = (
                    self.db.query(Test)
                    .filter(*same_slot, Test.lims_run_id.is_(None))
                    .order_by(Test.created_at)
                    .all()
                )
                for candidate in unclaimed:
                    has_results = (
                        self.db.query(Result.id)
                        .filter(Result.test_id == candidate.id, Result.active == True)  # noqa: E712
                        .first()
                    )
                    if not has_results:
                        candidate.lims_run_id = run.id
                        candidate.modified_by = self._user_id()
                        test = candidate
                        break
            if test:
                if test.asked_for_params is not None:
                    # Already frozen, including locked empty {}. Do not overwrite.
                    continue
                # Classic /tests left NULL: first start writes the snapshot.
                test.asked_for_params = params
                test.modified_by = self._user_id()
                continue
            sample = self.db.query(Sample).filter(Sample.id == sid).first()
            if not sample or not analysis:
                continue
            # WO-7 freeze outlives the run: a later run's Test keeps the
            # asked-for snapshot of the earlier Test for this sample.
            earlier = (
                self.db.query(Test.asked_for_params)
                .filter(*same_slot, Test.asked_for_params.isnot(None))
                .order_by(Test.created_at.desc())
                .first()
            )
            if earlier is not None:
                params = earlier[0]
            base_name = f"{sample.name}_{analysis.name}"
            name = base_name[:240]
            n = 0
            while (
                self.db.query(Test.id)
                .filter(Test.sample_id == sid, Test.name == name)
                .first()
            ):
                n += 1
                name = f"{base_name[:220]}_{n}"
            self.db.add(
                Test(
                    name=name,
                    sample_id=sid,
                    analysis_id=run.analysis_id,
                    lims_run_id=run.id,
                    status=status_row.id,
                    asked_for_params=params,
                    test_date=current_lab_day(),
                    technician_id=self._user_id(),
                    created_by=self._user_id(),
                    modified_by=self._user_id(),
                )
            )
        self.db.flush()
        from app.services.result_entry_service import ResultEntryService

        ResultEntryService(self.db, self._user_id()).ensure_rows(run)

    def _asked_for_params_snapshot(self, run: LimsRun, cohort_sample_id: uuid.UUID) -> dict:
        """Freeze asked-for assay params onto the dest Test.

        Lookup is the work order's asked-for (blood WGS kit still applies on
        the DNA tube), then parent lineage, then the cohort sample itself.
        Process QC LimsRuns (Qubit) do not steal the assay asked-for.
        """
        from models.asked_for import AskedFor

        asked = self._asked_for_from_work_order(run)
        if asked is None:
            asked = self._asked_for_from_lineage(cohort_sample_id, run.analysis_id)
        if asked is None:
            return {}
        return dict(asked.params or {})

    def _process_step_for_run(self, run: LimsRun):
        from models.entry import ELNProcess, ELNProcessStep, ELNProcessStepLimsRun

        step = (
            self.db.query(ELNProcessStep)
            .filter(ELNProcessStep.current_lims_run_id == run.id)
            .first()
        )
        if step is None:
            link = (
                self.db.query(ELNProcessStepLimsRun)
                .filter(ELNProcessStepLimsRun.lims_run_id == run.id)
                .first()
            )
            if link is not None:
                step = (
                    self.db.query(ELNProcessStep)
                    .filter(ELNProcessStep.id == link.process_step_id)
                    .first()
                )
        if step is None:
            return None, None
        process = (
            self.db.query(ELNProcess).filter(ELNProcess.id == step.process_id).first()
        )
        return process, step

    def _assert_process_step_accepts_types(
        self, run: LimsRun, sample_ids: List[uuid.UUID]
    ) -> None:
        """E-7: LimsRun start uses the process-step allow-list, not the analysis."""
        if not sample_ids:
            return
        process, step = self._process_step_for_run(run)
        if process is None or step is None:
            return
        from app.services.routing_service import (
            assert_instance_step_accepts_current_type,
        )

        assert_instance_step_accepts_current_type(
            self.db, process, step, extra_sample_ids=sample_ids
        )

    def _asked_for_from_work_order(self, run: LimsRun):
        from models.asked_for import AskedFor
        from models.work_order import WorkOrder

        process, step = self._process_step_for_run(run)
        if step is None or process is None or process.work_order_id is None:
            return None
        wo = (
            self.db.query(WorkOrder).filter(WorkOrder.id == process.work_order_id).first()
        )
        if wo is None:
            return None
        asked = (
            self.db.query(AskedFor).filter(AskedFor.id == wo.asked_for_id).first()
        )
        if asked is None or asked.analysis_id != run.analysis_id:
            return None
        return asked

    def _asked_for_from_lineage(self, sample_id: uuid.UUID, analysis_id: uuid.UUID):
        from models.asked_for import AskedFor
        from models.sample import Sample

        cursor: Optional[uuid.UUID] = sample_id
        seen: set = set()
        while cursor and cursor not in seen:
            seen.add(cursor)
            asked = (
                self.db.query(AskedFor)
                .filter(
                    AskedFor.sample_id == cursor,
                    AskedFor.analysis_id == analysis_id,
                    AskedFor.status == "routed",
                )
                .first()
            )
            if asked is not None:
                return asked
            sample = self.db.query(Sample).filter(Sample.id == cursor).first()
            cursor = sample.parent_sample_id if sample is not None else None
        return None

    def set_cohort(
        self,
        run_id: uuid.UUID,
        sample_ids: List[uuid.UUID],
        *,
        lock: bool = False,
    ) -> LimsRun:
        """Set cohort while draft/ordered; lock optional until start."""
        run = self._get_run_for_update(run_id)
        if run.status not in (LimsRunStatus.draft, LimsRunStatus.ordered):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cohort can only be set before the run is started",
            )
        existing = dict(run.cohort or {})
        if existing.get("locked_at"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cohort is locked",
            )
        from datetime import datetime, timezone
        from app.services.sample_access import require_accessible_sample

        seen = set()
        ids: List[str] = []
        for sid in sample_ids:
            s = str(sid)
            if s not in seen:
                seen.add(s)
                ids.append(s)
            require_accessible_sample(self.db, sid)
        if not ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="At least one sample_id is required",
            )
        cohort: dict = {"sample_ids": ids}
        if lock:
            cohort["locked_at"] = datetime.now(timezone.utc).isoformat()
        run.cohort = cohort
        run.modified_by = self._user_id()
        self._commit_refresh(run)
        return run

    def mark_results_received(self, run_id: uuid.UUID) -> LimsRun:
        """running → results_received (CRO lifecycle only)"""
        run = self._get_run_for_update(run_id)
        return self._transition(run, LimsRunStatus.results_received)

    def move_to_review(self, run_id: uuid.UUID) -> LimsRun:
        """running → complete (standard) or results_received → complete (CRO)"""
        run = self._get_run_for_update(run_id)
        return self._transition(run, LimsRunStatus.complete)

    def publish_run(self, run_id: uuid.UUID) -> LimsRun:
        """
        complete → published. Caller must have verified experiment:publish permission.

        When analysis_id is set, promotes lims_run_data → tests/results in the same
        transaction (P3). Conflicts with other runs abort publish.
        """
        run = self._get_run_for_update(run_id)
        current = LimsRunStatus(run.status)
        transitions = self._lifecycle_transitions(run)
        if LimsRunStatus.published not in transitions.get(current, set()):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Cannot transition from '{current.value}' to 'published'",
            )

        from app.services.result_promotion_service import ResultPromotionService

        promo = ResultPromotionService(self.db, current_user=self.current_user)
        if not run.analysis_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="analysis_id is required to publish",
            )
        self._require_wo7_tests(run)
        plan = promo.plan_promotion(run)
        if plan.conflict_count:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "promotion_conflict",
                    "message": (
                        "Cannot publish: some results already exist from another "
                        "run or manual entry. Resolve conflicts before publishing."
                    ),
                    "conflict_count": plan.conflict_count,
                    "errors": plan.errors[:20],
                    "preview": plan.to_dict(),
                },
            )
        if plan.errors:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "test_missing",
                    "message": (
                        "Test missing; Tests are created at LimsRun start (WO-7). "
                        "Publish refuses the whole run."
                    ),
                    "errors": plan.errors[:20],
                },
            )
        promo.apply_plan(run, plan)

        self._write_status(run, LimsRunStatus.published)
        self._commit_refresh(run)
        return run

    def _require_wo7_tests(self, run: LimsRun) -> None:
        """WO-7: refuse publish if any cohort sample lacks an active Test.

        Empty instrument data is the same Fail as a missing Test: do not
        publish a run that never minted Tests at start.
        """
        from models.test import Test

        cohort = dict(run.cohort or {})
        raw_ids = cohort.get("sample_ids") or []
        sample_ids = []
        for sid in raw_ids:
            sample_ids.append(sid if isinstance(sid, uuid.UUID) else uuid.UUID(str(sid)))
        if not sample_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "test_missing",
                    "message": (
                        "Test missing; Tests are created at LimsRun start (WO-7). "
                        "Publish refuses the whole run."
                    ),
                },
            )
        missing = []
        for sid in sample_ids:
            test = (
                self.db.query(Test)
                .filter(
                    Test.sample_id == sid,
                    Test.analysis_id == run.analysis_id,
                    Test.lims_run_id == run.id,
                    Test.active == True,  # noqa: E712
                )
                .first()
            )
            if not test:
                missing.append(str(sid))
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "test_missing",
                    "message": (
                        "Test missing; Tests are created at LimsRun start (WO-7). "
                        "Publish refuses the whole run."
                    ),
                    "sample_ids": missing,
                },
            )

    def promotion_preview(self, run_id: uuid.UUID) -> dict:
        """Dry-run of promote-on-publish (no DB writes)."""
        run = self.get_run(run_id)
        from app.services.result_promotion_service import ResultPromotionService

        promo = ResultPromotionService(self.db, current_user=self.current_user)
        plan = promo.plan_promotion(run, dry_run=True)
        return plan.to_dict()

    def cancel_run(self, run_id: uuid.UUID) -> LimsRun:
        """Non-terminal → canceled, only while no import row is stored.

        A run with imported data has already run. Fail it instead. The row
        lock makes a concurrent import either finish first (then this refuses)
        or wait and find the run canceled.
        """
        run = self._get_run_for_update(run_id)
        if has_imported_data(self.db, run.id):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "run_has_imported_data",
                    "message": (
                        "This run has imported data, so it has already run and "
                        "cannot be canceled. Fail the run instead, with a reason "
                        f"(POST /v1/lims-runs/{run.id}/fail)."
                    ),
                },
            )
        return self._transition(run, LimsRunStatus.canceled)

    def fail_run(self, run_id: uuid.UUID, reason: Optional[str]) -> LimsRun:
        """Mark the run failed and keep every imported row.

        SOP §13: one failed acceptance criterion fails the whole plate.
        Every cohort sample is rerun on a new plate. Nothing is deleted.
        """
        from app.core.required_reason import require_reason

        text = require_reason(
            reason,
            code="fail_reason_required",
            message="A reason is required to fail the run.",
        )
        run = self._get_run_for_update(run_id)
        self._assert_can_transition(run, LimsRunStatus.failed)
        from datetime import datetime, timezone

        # Write status first. update_status reloads the row; setting the fail
        # fields afterwards keeps them from being wiped by that refresh.
        self._write_status(run, LimsRunStatus.failed)
        run.status_reason = text
        run.rejected_at = datetime.now(timezone.utc)
        run.failed_by = self._user_id()
        run.modified_by = self._user_id()
        self._commit_refresh(run)
        return run

    def create_rerun(self, run_id: uuid.UUID, name: Optional[str] = None) -> LimsRun:
        """Draft run that replaces this one, with the same cohort samples.

        A failed plate's rerun includes every sample that was on it.
        """
        run = self.get_run(run_id)
        if run.status == LimsRunStatus.draft:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Start the run before creating a rerun",
            )
        if not run.analysis_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="analysis_id is required on every LIMS run",
            )
        self._assert_no_replace_cycle(run)
        cohort = dict(run.cohort or {})
        sample_ids = [str(sid) for sid in (cohort.get("sample_ids") or [])]
        rerun_name = (name or "").strip() or f"{run.name} rerun"
        rerun_name = self._unique_run_name(rerun_name)
        reason = (run.status_reason or "").strip()
        description = f"Rerun of {run.name}."
        if reason:
            description = f"{description} Replaced run: {reason}"
        created = self.run_repo.create(
            name=rerun_name,
            experiment_template_id=run.experiment_template_id,
            description=description[:4000],
            created_by=self._user_id(),
            analysis_id=run.analysis_id,
        )
        created.replaces_run_id = run.id
        created.cohort = {"sample_ids": sample_ids}
        created.modified_by = self._user_id()
        self._commit_refresh(created)
        return created

    def _unique_run_name(self, base: str) -> str:
        candidate = base[:255]
        if not self.run_repo.get_by_name(candidate):
            return candidate
        n = 2
        while n < 1000:
            suffix = f" {n}"
            candidate = f"{base[: 255 - len(suffix)]}{suffix}"
            if not self.run_repo.get_by_name(candidate):
                return candidate
            n += 1
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"LIMS run '{base}' already exists",
        )

    def _assert_no_replace_cycle(self, run: LimsRun) -> None:
        seen = {run.id}
        current = run.replaces_run_id
        while current is not None:
            if current in seen:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Rerun link would cycle",
                )
            seen.add(current)
            if len(seen) > 20:
                break
            parent = (
                self.db.query(LimsRun.replaces_run_id)
                .filter(LimsRun.id == current)
                .scalar()
            )
            current = parent

    # ---------- Data import ----------

    def import_data(
        self,
        run_id: uuid.UUID,
        rows: List[LimsRunDataRow],
        *,
        instrument_id: Optional[uuid.UUID] = None,
        cro_source_id: Optional[uuid.UUID] = None,
        parser_id: Optional[uuid.UUID] = None,
        filename: Optional[str] = None,
    ) -> ImportDataResponse:
        """
        Import pre-parsed rows. Prefer import_file() for CSV with parser resolution.
        Still requires analysis + instrument|CRO + active parser when source provided.
        """
        run = self._get_run_for_update(run_id)
        self._assert_import_allowed(run)
        if not run.analysis_id:
            raise HTTPException(400, "Run requires analysis_id before import")

        import_id = None
        parser = None
        if not (instrument_id or cro_source_id or parser_id):
            role = getattr(getattr(self.current_user, "role", None), "name", None)
            if role != "Administrator":
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail={
                        "code": "import_source_required",
                        "message": "JSON import requires an instrument or CRO source.",
                    },
                )
            logger.info(
                "json_import_without_instrument run_id=%s user_id=%s",
                run_id,
                self._user_id(),
            )
            imp = self._create_import_event(
                run_id=run_id,
                instrument_id=None,
                cro_source_id=None,
                parser_id=None,
                filename="admin_override",
                note="type not checked",
            )
            import_id = imp.id
        if instrument_id or cro_source_id or parser_id:
            self._refuse_cro_source_on_standard_run(
                run, cro_source_id=cro_source_id, instrument_id=instrument_id
            )
            resolved_instrument = instrument_id
            if resolved_instrument:
                from app.services.instrument_eligibility import refuse_ineligible_instrument

                refuse_ineligible_instrument(self.db, resolved_instrument)
            parser = self.data_parser_svc.resolve_for_import(
                analysis_id=run.analysis_id,
                instrument_id=instrument_id,
                cro_source_id=cro_source_id,
                parser_id=parser_id,
                run_instrument_type_id=self._run_type_for_import(run),
            )
            self._refuse_cro_source_on_standard_run(
                run,
                cro_source_id=cro_source_id,
                instrument_id=instrument_id,
                parser=parser,
            )
            resolved_instrument = instrument_id or parser.instrument_id
            if resolved_instrument:
                self._assert_import_instrument_type(run, resolved_instrument)
                from app.services.instrument_eligibility import refuse_ineligible_instrument

                refuse_ineligible_instrument(self.db, resolved_instrument)
            imp = self._create_import_event(
                run_id=run_id,
                instrument_id=resolved_instrument,
                cro_source_id=cro_source_id or parser.cro_source_id,
                parser_id=parser.id,
                filename=filename,
            )
            import_id = imp.id
            expected_fields = {
                col.get("field_name") for col in (parser.parser_config or {}).get("columns", [])
            }
            if expected_fields:
                for i, row in enumerate(rows):
                    missing = expected_fields - set(row.row_data.keys())
                    if missing:
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail=f"Row {i}: missing expected columns: {sorted(missing)}",
                        )

        row_dicts = [
            {
                "container_id": row.container_id,
                "well_position": row.well_position,
                "sample_id": row.sample_id,
                "sample_key": row.sample_key,
                "row_data": row.row_data,
                "import_id": import_id,
            }
            for row in rows
        ]
        parser_config = parser.parser_config if parser is not None else None
        if parser_config is None and rows and any(r.sample_key for r in rows):
            parser_config = {"sample_col": "__explicit__", "columns": []}
        link_rows(
            self.db,
            row_dicts,
            parser_config=parser_config,
            on_run=cohort_sample_ids(run),
        )
        created_rows = self.data_repo.bulk_create(run_id, row_dicts, self._user_id())
        self.db.flush()
        self.db.commit()

        return ImportDataResponse(
            imported=len(created_rows),
            skipped=0,
            rows=[LimsRunDataRead.model_validate(r) for r in created_rows],
        )

    def import_file(
        self,
        run_id: uuid.UUID,
        file_bytes: bytes,
        *,
        instrument_id: Optional[uuid.UUID] = None,
        cro_source_id: Optional[uuid.UUID] = None,
        parser_id: Optional[uuid.UUID] = None,
        filename: Optional[str] = None,
    ) -> ImportFileResponse:
        """Parse file with resolved data parser and import rows.

        The file is parsed before the run row is locked, so a slow parse does
        not hold up cancel or fail. The status and analysis are checked again
        under the lock.
        """
        run = self.get_run(run_id)
        self._assert_import_allowed(run)
        if not run.analysis_id:
            raise HTTPException(400, "Run requires analysis_id before import")
        analysis_id = run.analysis_id

        self._refuse_cro_source_on_standard_run(
            run, cro_source_id=cro_source_id, instrument_id=instrument_id
        )
        if instrument_id:
            from app.services.instrument_eligibility import refuse_ineligible_instrument

            refuse_ineligible_instrument(self.db, instrument_id)
        parser = self.data_parser_svc.resolve_for_import(
            analysis_id=analysis_id,
            instrument_id=instrument_id,
            cro_source_id=cro_source_id,
            parser_id=parser_id,
            run_instrument_type_id=self._run_type_for_import(run),
        )
        self._refuse_cro_source_on_standard_run(
            run,
            cro_source_id=cro_source_id,
            instrument_id=instrument_id,
            parser=parser,
        )
        resolved_instrument = instrument_id or parser.instrument_id
        if resolved_instrument:
            self._assert_import_instrument_type(run, resolved_instrument)
            from app.services.instrument_eligibility import refuse_ineligible_instrument

            refuse_ineligible_instrument(self.db, resolved_instrument)
        rows, warnings, _hard = InstrumentDataService(parser.parser_config).parse(
            file_bytes, raise_on_hard=True
        )
        if not rows:
            raise HTTPException(422, "No rows imported")

        run = self._get_run_for_update(run_id)
        self._assert_import_allowed(run)
        self.db.expire(run, ["experiment_template"])
        self._refuse_cro_source_on_standard_run(
            run,
            cro_source_id=cro_source_id,
            instrument_id=instrument_id,
            parser=parser,
        )
        if run.analysis_id != analysis_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "run_changed",
                    "message": "The run's analysis changed while the file was parsed. Import again.",
                },
            )
        # The instrument may have gone down, retired, or overdue while the
        # file was parsed or while this caller waited on the run lock.
        if instrument_id:
            from app.services.instrument_eligibility import refuse_ineligible_instrument

            refuse_ineligible_instrument(self.db, instrument_id)
        if resolved_instrument:
            self._assert_import_instrument_type(run, resolved_instrument)
            from app.services.instrument_eligibility import refuse_ineligible_instrument

            refuse_ineligible_instrument(self.db, resolved_instrument)

        imp = self._create_import_event(
            run_id=run_id,
            instrument_id=resolved_instrument,
            cro_source_id=cro_source_id or parser.cro_source_id,
            parser_id=parser.id,
            filename=filename,
        )
        row_dicts = [
            {
                "container_id": row.container_id,
                "well_position": row.well_position,
                "sample_id": row.sample_id,
                "sample_key": row.sample_key,
                "row_data": row.row_data,
                "import_id": imp.id,
            }
            for row in rows
        ]
        unmatched = link_rows(
            self.db,
            row_dicts,
            parser_config=parser.parser_config,
            on_run=cohort_sample_ids(run),
        )
        for row in row_dicts:
            if row.get("sample_id") and row.get("link_note"):
                label = row.get("well_position") or row.get("sample_key") or "row"
                warnings.append(f"{label}: {row['link_note']}")
        created = self.data_repo.bulk_create(run_id, row_dicts, self._user_id())
        self.db.flush()
        self.db.commit()
        linked = sum(1 for row in row_dicts if row.get("sample_id"))
        return ImportFileResponse(
            imported=len(created),
            skipped=0,
            linked=linked,
            unmatched_count=len(unmatched),
            unmatched=[UnmatchedImportRow.model_validate(item) for item in unmatched],
            warnings=warnings,
            import_id=imp.id,
            parser_id=parser.id,
        )

    def list_imports(self, run_id: uuid.UUID) -> List[LimsRunImportRead]:
        self.get_run(run_id)
        rows = (
            self.db.query(LimsRunImport)
            .filter(LimsRunImport.lims_run_id == run_id)
            .order_by(LimsRunImport.imported_at.desc())
            .all()
        )
        out: List[LimsRunImportRead] = []
        for r in rows:
            out.append(
                LimsRunImportRead(
                    id=r.id,
                    lims_run_id=r.lims_run_id,
                    instrument_id=r.instrument_id,
                    cro_source_id=r.cro_source_id,
                    parser_id=r.parser_id,
                    filename=r.filename,
                    note=r.note,
                    imported_at=r.imported_at,
                    imported_by=r.imported_by,
                    parser_name=r.parser.name if r.parser else None,
                    parser_version=r.parser.version if r.parser else None,
                    instrument_name=r.instrument.name if r.instrument else None,
                    cro_source_name=r.cro_source.name if r.cro_source else None,
                )
            )
        return out

    def _assert_import_allowed(self, run: LimsRun) -> None:
        _import_allowed = {LimsRunStatus.running, LimsRunStatus.results_received}
        if run.status not in _import_allowed:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Data import requires status 'running' or 'results_received'; "
                    f"current status is '{run.status.value}'"
                ),
            )

    def _run_type_for_import(self, run: LimsRun) -> Optional[uuid.UUID]:
        from app.services.instrument_slots import run_is_cro

        if run_is_cro(run):
            return None
        return run.instrument_type_id

    def _refuse_cro_source_on_standard_run(
        self,
        run: LimsRun,
        *,
        cro_source_id: Optional[uuid.UUID],
        instrument_id: Optional[uuid.UUID] = None,
        parser=None,
    ) -> None:
        """CRO-source import on a non-CRO run is 422 unless a typed instrument is present.

        CRO-lifecycle runs keep skipping the type and eligibility gates.
        """
        from app.services.instrument_slots import (
            CRO_IMPORT_REQUIRES_CRO_RUN,
            run_is_cro,
        )

        if run_is_cro(run):
            return
        cro = cro_source_id or getattr(parser, "cro_source_id", None)
        resolved = instrument_id or getattr(parser, "instrument_id", None)
        if cro and not resolved:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": CRO_IMPORT_REQUIRES_CRO_RUN,
                    "message": (
                        "A CRO source import is allowed only on a CRO-lifecycle "
                        "run, or together with a typed instrument."
                    ),
                },
            )

    def _assert_import_instrument_type(
        self, run: LimsRun, instrument_id: uuid.UUID
    ) -> None:
        from app.services.instrument_slots import (
            assert_run_instrument_type,
            run_is_cro,
        )

        if run_is_cro(run):
            return
        assert_run_instrument_type(
            self.db,
            run_type_id=run.instrument_type_id,
            instrument_id=instrument_id,
        )

    def _create_import_event(
        self,
        *,
        run_id: uuid.UUID,
        instrument_id: Optional[uuid.UUID],
        cro_source_id: Optional[uuid.UUID],
        parser_id: Optional[uuid.UUID],
        filename: Optional[str],
        note: Optional[str] = None,
    ) -> LimsRunImport:
        imp = LimsRunImport(
            id=uuid.uuid4(),
            lims_run_id=run_id,
            instrument_id=instrument_id,
            cro_source_id=cro_source_id,
            parser_id=parser_id,
            filename=filename,
            note=note,
            imported_by=self._user_id(),
        )
        self.db.add(imp)
        self.db.flush()
        if instrument_id:
            from app.core.lab_time import current_lab_day
            from models.instrument import InstrumentUse

            use = InstrumentUse(
                instrument_id=instrument_id,
                lims_run_id=run_id,
                analysis_id=self.get_run(run_id).analysis_id,
                used_on=current_lab_day(),
                note="Recorded automatically from import",
                created_by=self._user_id(),
                modified_by=self._user_id(),
            )
            self.db.add(use)
            self.db.flush()
        return imp

    def get_data_rows(
        self,
        run_id: uuid.UUID,
        page: int = 1,
        size: int = 100,
    ) -> Tuple[List[LimsRunData], int]:
        self.get_run(run_id)  # 404 guard
        return self.data_repo.list_for_run(run_id, page=page, size=size)

    # ---------- Worklist export ----------

    def export_worklist_csv(self, run_id: uuid.UUID) -> str:
        """
        Generate a generic CSV robot worklist (source_well, dest_well, volume).
        Raises 400 if template has no robot_worklist_config.
        Raises 400 if template has unreviewed mandatory fields (mandatory_review_count > 0).
        """
        run = self.get_run(run_id)

        worklist_config = self.worklist_repo.get_for_template(run.experiment_template_id)
        if not worklist_config:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Template has no robot worklist config. Cannot generate worklist.",
            )

        # Enforce mandatory_review at service layer
        template_def = getattr(run.experiment_template, "template_definition", None) or {}
        mandatory_count = template_def.get("mandatory_review_count", 0)
        if mandatory_count > 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Template has {mandatory_count} field(s) requiring scientist review. "
                    "Confirm all mandatory fields before generating the worklist."
                ),
            )

        data_rows = self.data_repo.list_all_for_run(run_id)
        if not data_rows:
            # Empty run: return headers-only CSV
            return "source_well,dest_well,volume\n"

        steps = worklist_config.worklist_config.get("steps", [])
        if not steps:
            return "source_well,dest_well,volume\n"

        step = steps[0]  # MVP: use first step config
        source_col = step.get("source_well_col", "source_well")
        dest_col = step.get("dest_well_col", "dest_well")
        volume_col = step.get("volume_col", "volume")

        worklist_rows = []
        for index, row in enumerate(data_rows, start=1):
            rd = row.row_data or {}
            try:
                volume = numeric_cell(rd.get(volume_col))
            except ValueError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Imported row {index} has a non-numeric value in volume "
                        f"column '{volume_col}'. Correct the import before "
                        "generating the worklist."
                    ),
                )
            worklist_rows.append({
                "source_well": text_cell(rd.get(source_col)),
                "dest_well": text_cell(rd.get(dest_col)),
                "volume": volume,
            })

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=["source_well", "dest_well", "volume"])
        writer.writeheader()
        writer.writerows(worklist_rows)
        return output.getvalue()
