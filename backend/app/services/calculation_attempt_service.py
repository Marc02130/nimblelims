"""Calculate one result-entry row and record the attempt (calculations S9).

CALC-REQ-30 (provenance), 49 (the calculation write), 4a (timeouts recorded),
25 (stops clear the row), 21 (run summary), 58 (a metadata analyte is read as
an analyte). OQ-CALC-25 Spec default: provenance lives on the attempt row and
the result-entry row links to it.

A calculation run is every eligible row of one LIMS run (one row, when the
call names a row). Three steps, so no transaction is open while R runs:

1. Read the rows, the run, the active configurations, the units, the saved
   formulas, and the referenced rows on the same Test. Any refusal here is
   HTTP 400 and writes nothing. Then the transaction is released.
2. When at least one row's configuration calls an R route, read ``/health``
   once and accept or refuse the run (CALC-REQ-4, 4a). A run whose
   configurations call no R route never calls R. A refusal is HTTP 400 and
   writes nothing. Once accepted, every row is computed. Nothing is written
   yet. An R refusal that is not a timeout aborts the run: HTTP 400, and no
   row of the run is written. A timeout is a stage stop on that row.
3. Lock the rows, check that nothing read in step 1 changed (HTTP 409 when it
   did; nothing is written), then insert every attempt and write calculated,
   reported, and the link in one transaction. A stop writes both values empty.

S9 reads the row's own raw value (``run_field`` on the experiment sample data
entry, field ``raw_result``, no match field) and a reference to another
analyte's row on the same Test. S10 reads other run fields and
``lims_run_data.row_data`` from that same run (CALC-REQ-50, 52). The run id
is the Test's. A supplied run id that is not the Test's stops
``reference_missing`` and returns no id and no value. Nothing here writes
``results``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import release_transaction
from app.services.calculation_catalog_decimal import UnitFactor, load_unit_factor
from app.services.calculation_config import (
    BINDING_REFERENCE,
    BINDING_RUN_FIELD,
    STATE_ACTIVE,
)
from app.services.calculation_config_service import (
    _collect_saved_formulas,
    _collect_unit_ids,
    _load_saved_formulas,
)
from app.services.calculation_same_run import (
    RunReads,
    load_run_reads,
    read_run_field,
    scope_stop,
)
from app.services.calculation_runner import (
    InputRead,
    Knocked,
    Plan,
    PlanRefused,
    ReadStop,
    RunContext,
    RunOutcome,
    prepare_plan,
    run_plan,
    uses_r,
)
from app.services.calculation_analysis_release import require_released
from app.services.calculation_runtime import CalculationCallRefused, begin_calculation_call
from app.services.r_calculator_client import RCalculatorClient
from app.services.result_entry_service import (
    RESULTS_ENTRY_TYPE,
    ResultEntryService,
    calculation_write,
    refuse,
)
from models.analysis import Analyte, Analysis, AnalysisAnalyte
from models.calculation import CalculationAttempt
from models.entry import ResultEntry
from models.flexible_experiment import LimsRun, LimsRunStatus
from models.unit import Unit
from models.user import User

RAW_FIELD = "raw_result"
REFERENCE_MISSING = "reference_missing"
REFERENCE_AMBIGUOUS = "reference_ambiguous"
REFERENCE_STOPPED = "reference_stopped"


def calculation_r_client() -> RCalculatorClient:
    """The R client the calculation routes use. Tests override this dependency."""
    return RCalculatorClient()


def gate(r_client: Any) -> Tuple[str, str]:
    """Accept or refuse one R call. Returns the lock hash and built image digest."""
    try:
        health = r_client.fetch_health_body()
        lock = begin_calculation_call(health)
    except CalculationCallRefused as exc:
        raise refuse_call(exc) from exc
    return lock.lock_hash, str(health["R_IMAGE_DIGEST"])


def accept_call(r_client: Any, needs_r: bool) -> Tuple[Optional[str], Optional[str]]:
    """One gate at the start of a run, and only when a row calls R.

    A run with no R stage does not touch the R client. The lock hash and the
    built image digest are then empty: there is no calculator lock to record.
    """
    if not needs_r:
        return None, None
    return gate(r_client)


def refuse_call(exc: CalculationCallRefused) -> HTTPException:
    return refuse(exc.code, f"The calculation call is refused: {exc.detail}")


def refuse_plan(exc: PlanRefused) -> HTTPException:
    detail: Dict[str, Any] = {"code": exc.code, "message": exc.message}
    if exc.stage is not None:
        detail["stage"] = exc.stage
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def unit_lookup_for(db: Session, names: Sequence[Optional[str]]) -> Dict[str, Optional[UnitFactor]]:
    """Load every unit the run can name, before the transaction is released."""
    return {name: load_unit_factor(db, name) for name in {n for n in names if n}}


def unit_names_for(db: Session, unit_ids: Sequence[str]) -> Dict[str, str]:
    ids: List[UUID] = []
    for raw in unit_ids:
        try:
            ids.append(UUID(str(raw)))
        except ValueError:
            continue
    if not ids:
        return {}
    rows = db.execute(select(Unit.id, Unit.name).where(Unit.id.in_(ids))).all()
    return {str(unit_id): name for unit_id, name in rows}


def load_plan(db: Session, rule: AnalysisAnalyte) -> Plan:
    config = rule.calculation_config
    saved = _load_saved_formulas(db, _collect_saved_formulas(config))
    try:
        return prepare_plan(config, saved)
    except PlanRefused as exc:
        raise refuse_plan(exc) from exc


def pairing_unit_name(db: Session, rule: AnalysisAnalyte) -> Optional[str]:
    if rule.pairing_unit_id is None:
        return None
    return db.execute(select(Unit.name).where(Unit.id == rule.pairing_unit_id)).scalar_one_or_none()


# ---- the reads ------------------------------------------------------------------


@dataclass(frozen=True)
class _ReferenceRow:
    id: UUID
    replicate: int
    calculated: Optional[str]
    reported: Optional[str]
    knocked_out: bool
    attempt_id: Optional[UUID]
    attempt_stopped: bool


@dataclass(frozen=True)
class _Snapshot:
    """Everything step 1 read. Step 3 compares a fresh copy to it."""

    raw_result: Optional[str]
    raw_units: Optional[str]
    knocked_out: bool
    attempt_id: Optional[UUID]
    config_version: Optional[int]
    config_state: Optional[str]
    analysis_version: int
    references: Tuple[Tuple[str, Tuple[_ReferenceRow, ...]], ...]
    sample_id: Optional[UUID]
    sample_name: Optional[str]
    parent_sample_id: Optional[UUID]
    project_id: Optional[UUID]
    derived_run_id: UUID
    scope_stop: Optional[str]
    run_reads: RunReads


def _reference_ids(plan: Plan) -> List[str]:
    return sorted(
        {
            str(binding.get("analyte_id"))
            for _stage, _name, binding in plan.bindings()
            if binding.get("kind") == BINDING_REFERENCE
        }
    )


def _read_references(db: Session, row: ResultEntry, analyte_ids: Sequence[str]) -> Dict[str, Tuple[_ReferenceRow, ...]]:
    found: Dict[str, Tuple[_ReferenceRow, ...]] = {}
    for analyte_id in analyte_ids:
        rows = db.execute(
            select(ResultEntry, CalculationAttempt.status)
            .outerjoin(CalculationAttempt, CalculationAttempt.id == ResultEntry.calculation_attempt_id)
            .where(ResultEntry.test_id == row.test_id, ResultEntry.analyte_id == UUID(analyte_id))
            .order_by(ResultEntry.replicate)
        ).all()
        found[analyte_id] = tuple(
            _ReferenceRow(
                id=entry.id,
                replicate=entry.replicate,
                calculated=entry.calculated_result,
                reported=entry.reported_result,
                knocked_out=bool(entry.knocked_out),
                attempt_id=entry.calculation_attempt_id,
                attempt_stopped=attempt_status == "stopped",
            )
            for entry, attempt_status in rows
        )
    return found


def _snapshot(
    db: Session,
    row: ResultEntry,
    rule: AnalysisAnalyte,
    plan_refs: Sequence[str],
    path_run_id: UUID,
    supplied_run_id: Optional[str] = None,
    run_reads: Optional[RunReads] = None,
) -> _Snapshot:
    version = db.execute(select(Analysis.version).where(Analysis.id == rule.analysis_id)).scalar_one()
    references = _read_references(db, row, plan_refs)
    sample = row.test.sample
    derived = row.test.lims_run_id
    return _Snapshot(
        raw_result=row.raw_result,
        raw_units=row.raw_units,
        knocked_out=bool(row.knocked_out),
        attempt_id=row.calculation_attempt_id,
        config_version=rule.calculation_config_version,
        config_state=rule.calculation_config_state,
        analysis_version=int(version),
        references=tuple(sorted(references.items())),
        sample_id=None if sample is None else sample.id,
        sample_name=None if sample is None else sample.name,
        parent_sample_id=None if sample is None else sample.parent_sample_id,
        project_id=None if sample is None else sample.project_id,
        derived_run_id=derived,
        scope_stop=scope_stop(derived, path_run_id, supplied_run_id),
        run_reads=load_run_reads(db, derived) if run_reads is None else run_reads,
    )


@dataclass(frozen=True)
class _Computed:
    """A row computed in this run and not yet written. Later rows can read it."""

    attempt_id: UUID
    calculated: Optional[str]
    reported: Optional[str]
    stopped: bool


class RowReader:
    """Reads the row's own raw value and same-Test references from a snapshot.

    ``computed`` holds rows this run has already calculated. Their values are
    not in the database yet, because the run writes only after every row is
    computed.
    """

    def __init__(
        self,
        row_id: UUID,
        entry_id: UUID,
        test_id: UUID,
        snapshot: _Snapshot,
        names: Optional[Mapping[str, str]] = None,
        computed: Optional[Mapping[UUID, _Computed]] = None,
    ) -> None:
        self._row_id = row_id
        self._entry_id = entry_id
        self._test_id = test_id
        self._snapshot = snapshot
        self._references = dict(snapshot.references)
        self._names = dict(names or {})
        self._computed = computed or {}

    def read(self, binding: Mapping[str, Any]) -> InputRead:
        if self._snapshot.scope_stop:
            raise ReadStop(REFERENCE_MISSING, self._snapshot.scope_stop)
        if binding.get("kind") == BINDING_RUN_FIELD:
            if not _own_raw(binding):
                return read_run_field(
                    binding,
                    self._snapshot.run_reads,
                    self._snapshot.sample_id,
                    self._snapshot.sample_name,
                    self._snapshot.parent_sample_id,
                    self._snapshot.project_id,
                    self._snapshot.derived_run_id,
                )
            value = self._snapshot.raw_result
            return InputRead(
                value,
                unit=self._snapshot.raw_units,
                sources=(
                    {
                        "kind": BINDING_RUN_FIELD,
                        "entry_id": str(self._entry_id),
                        "record_id": str(self._row_id),
                        "field": RAW_FIELD,
                        "value": value,
                        "units": self._snapshot.raw_units,
                    },
                ),
            )
        analyte_id = str(binding.get("analyte_id"))
        column = str(binding.get("value"))
        rows = tuple(self._seen(ref) for ref in self._references.get(analyte_id, ()))
        if not rows:
            raise ReadStop(REFERENCE_MISSING, f"analyte {analyte_id} has no row on this Test")
        if len(rows) > 1:
            name = self._names.get(analyte_id, analyte_id)
            raise ReadStop(
                REFERENCE_AMBIGUOUS,
                f"{name} has {len(rows)} rows on this Test. A reference can be read only when "
                "the Test has exactly one row for that analyte.",
            )
        ref = rows[0]
        value = ref.calculated if column == "calculated" else ref.reported
        source = {
            "kind": BINDING_REFERENCE,
            "analyte_id": analyte_id,
            "test_id": str(self._test_id),
            "record_id": str(ref.id),
            "replicate": ref.replicate,
            "field": f"{column}_result",
            "value": value,
            "attempt_id": None if ref.attempt_id is None else str(ref.attempt_id),
            "knocked_out": ref.knocked_out,
        }
        if ref.knocked_out:
            return InputRead(Knocked(value), sources=(source,))
        if ref.attempt_stopped:
            raise ReadStop(REFERENCE_STOPPED, f"the calculation of analyte {analyte_id} on this Test stopped")
        if value is None:
            raise ReadStop(REFERENCE_MISSING, f"analyte {analyte_id} has no {column} value on this Test")
        return InputRead(value, sources=(source,))

    def _seen(self, ref: _ReferenceRow) -> _ReferenceRow:
        computed = self._computed.get(ref.id)
        if computed is None:
            return ref
        return _ReferenceRow(
            id=ref.id,
            replicate=ref.replicate,
            calculated=computed.calculated,
            reported=computed.reported,
            knocked_out=ref.knocked_out,
            attempt_id=computed.attempt_id,
            attempt_stopped=computed.stopped,
        )


def _own_raw(binding: Mapping[str, Any]) -> bool:
    """The row's own raw value: experiment sample data, ``raw_result``, no match field."""
    return (
        binding.get("kind") == BINDING_RUN_FIELD
        and binding.get("entry_type") == RESULTS_ENTRY_TYPE
        and binding.get("field_name") == RAW_FIELD
        and binding.get("match") is None
    )


def check_bindings(plan: Plan, raw_units: Optional[str], pairing_unit: Optional[str]) -> None:
    """Refuse a raw-unit clash on the row's own raw value, before any call is accepted.

    Other run fields are read from the same LIMS run (S10). A missing one is a
    stage stop, not a refusal.
    """
    for stage, input_name, binding in plan.bindings():
        if not _own_raw(binding):
            continue
        converts = stage.function is not None and stage.function.name == "convert_units" and input_name == "value"
        if raw_units is not None and not converts and raw_units != pairing_unit:
            analysis_unit = pairing_unit if pairing_unit else "no unit"
            raise refuse_plan(
                PlanRefused(
                    "raw_units_differ",
                    f"The raw value is in {raw_units}, and the analyte's unit on the analysis is "
                    f"{analysis_unit}. Those units differ. Add a convert_units stage that reads this raw value.",
                    stage.id,
                )
            )


# ---- the attempt --------------------------------------------------------------


def attempt_response(row: CalculationAttempt) -> Dict[str, Any]:
    return {
        "id": row.id,
        "result_entry_id": row.result_entry_id,
        "test_id": row.test_id,
        "analyte_id": row.analyte_id,
        "lims_run_id": row.lims_run_id,
        "analysis_id": row.analysis_id,
        "status": row.status,
        "stop_code": row.stop_code,
        "stop_stage": row.stop_stage,
        "stop_detail": row.stop_detail,
        "formula_error": row.formula_error,
        "run_summary": row.run_summary,
        "summary_check": row.summary_check,
        "summary_code": row.summary_code,
        "lock_hash": row.lock_hash,
        "built_image_digest": row.built_image_digest,
        "configuration_name": row.configuration_name,
        "configuration_version": row.configuration_version,
        "analysis_version": row.analysis_version,
        "function_versions": row.function_versions,
        "formula_versions": row.formula_versions,
        "inputs_read": row.inputs_read,
        "values_used": row.values_used,
        "knocked_out_points": row.knocked_out_points,
        "flags": row.flags,
        "stages": row.stages,
        "calculated_result": row.calculated_result,
        "reported_result": row.reported_result,
        "result_note": row.result_note,
        "created_at": row.created_at,
        "created_by": row.created_by,
    }


def _active_rule(db: Session, analysis_id: UUID, analyte_id: UUID) -> AnalysisAnalyte:
    rule = db.execute(
        select(AnalysisAnalyte).where(
            AnalysisAnalyte.analysis_id == analysis_id,
            AnalysisAnalyte.analyte_id == analyte_id,
        )
    ).scalar_one_or_none()
    if rule is None or rule.calculation_config is None or rule.calculation_config_state != STATE_ACTIVE:
        raise refuse(
            "configuration_not_active",
            "This analyte has no active calculation configuration on the run's analysis. "
            "An Admin activates a configuration before it runs.",
        )
    return rule


def _check_row(db: Session, service: ResultEntryService, row: ResultEntry) -> LimsRun:
    run = db.get(LimsRun, row.test.lims_run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LIMS run not found")
    if run.status == LimsRunStatus.published:
        raise refuse("run_published", "This LIMS run is published. Its rows are not calculated again.")
    if run.analysis_id is None:
        raise refuse("run_has_no_analysis", "This LIMS run has no analysis, so it has no calculation.")
    if row.knocked_out:
        raise refuse(
            "row_knocked_out",
            "This row is knocked out. A knocked-out row has no calculated or reported value.",
        )
    if row.calculation_attempt_id is not None:
        raise refuse(
            "already_calculated",
            "This row already has a calculation attempt. Recalculation is a later slice.",
        )
    return run


@dataclass
class _Prepared:
    """One row, read and checked, ready to compute. Nothing here is written yet."""

    row_id: UUID
    entry_id: UUID
    test_id: UUID
    analyte_id: UUID
    run_id: UUID
    analysis_id: UUID
    attempt_id: UUID
    order: int
    replicate: int
    plan: Plan
    pairing: Optional[str]
    snapshot: _Snapshot
    unit_names: Dict[str, str]
    lookup: Dict[str, Optional[UnitFactor]]
    configuration_name: str
    configuration_version: int
    names: Dict[str, str]
    refs: List[str]
    supplied_run_id: Optional[str] = None


def _analyte_names(db: Session, analyte_ids: Sequence[Any]) -> Dict[str, str]:
    ids: List[UUID] = []
    for raw in analyte_ids:
        try:
            ids.append(UUID(str(raw)))
        except (TypeError, ValueError):
            continue
    if not ids:
        return {}
    rows = db.execute(select(Analyte.id, Analyte.name).where(Analyte.id.in_(ids))).all()
    return {str(analyte_id): name for analyte_id, name in rows}


def _prepare_row(
    db: Session,
    run: LimsRun,
    row: ResultEntry,
    rule: AnalysisAnalyte,
    supplied_run_id: Optional[str] = None,
    run_reads: Optional[RunReads] = None,
) -> _Prepared:
    plan = load_plan(db, rule)
    pairing = pairing_unit_name(db, rule)
    check_bindings(plan, row.raw_units, pairing)
    refs = _reference_ids(plan)
    names = _analyte_names(db, [row.analyte_id, *refs])
    snapshot = _snapshot(db, row, rule, refs, run.id, supplied_run_id, run_reads)
    unit_ids = _collect_unit_ids(rule.calculation_config)
    unit_names = unit_names_for(db, unit_ids)
    return _Prepared(
        row_id=row.id,
        entry_id=row.entry_id,
        test_id=row.test_id,
        analyte_id=row.analyte_id,
        run_id=run.id,
        analysis_id=run.analysis_id,
        attempt_id=uuid4(),
        order=int(rule.calculation_order or 0),
        replicate=int(row.replicate or 0),
        plan=plan,
        pairing=pairing,
        snapshot=snapshot,
        unit_names=unit_names,
        lookup=unit_lookup_for(db, [pairing, row.raw_units, *unit_names.values()]),
        configuration_name=rule.calculation_config_name or plan.name,
        configuration_version=int(rule.calculation_config_version or 0),
        names=names,
        refs=refs,
        supplied_run_id=supplied_run_id,
    )


def _run_rows(db: Session, run_id: UUID) -> List[ResultEntry]:
    from models.entry import Entry

    return list(
        db.execute(
            select(ResultEntry)
            .join(Entry, Entry.id == ResultEntry.entry_id)
            .where(Entry.lims_run_id == run_id)
            .order_by(ResultEntry.display_order, ResultEntry.replicate, ResultEntry.id)
        ).scalars()
    )


def _abort(exc: HTTPException, row_id: UUID) -> HTTPException:
    """A failure while computing writes nothing. Say so, and name the row."""
    detail = dict(exc.detail) if isinstance(exc.detail, Mapping) else {"message": str(exc.detail)}
    detail["result_entry_id"] = str(row_id)
    message = str(detail.get("message") or "The calculation was refused.")
    if "Nothing was written" not in message and "Nothing in this run was written" not in message:
        detail["message"] = message.rstrip(".") + ". Nothing in this run was written."
    return HTTPException(status_code=exc.status_code, detail=detail)


def _compute_and_write(
    db: Session, user: User, r_client: Any, prepared: Sequence[_Prepared]
) -> List[Tuple[CalculationAttempt, ResultEntry]]:
    """Compute every row, then write them in one transaction.

    A refusal while computing, including an R refusal that is not a timeout,
    writes no attempt and no value. The error is the response; it is not stored
    as an attempt. An attempt is the record of a calculation that was accepted
    and ran, including one that stopped. A refused call was not accepted.
    """
    needs_r = any(uses_r(item.plan) for item in prepared)
    release_transaction(db, keep_loaded=True)
    try:
        lock_hash, digest = accept_call(r_client, needs_r)
    except HTTPException as exc:
        raise _abort(exc, prepared[0].row_id) from exc

    computed: Dict[UUID, _Computed] = {}
    outcomes: List[Tuple[_Prepared, RunOutcome]] = []
    for item in sorted(prepared, key=lambda row: (row.order, row.replicate, str(row.row_id))):
        ctx = RunContext(
            reader=RowReader(
                item.row_id, item.entry_id, item.test_id, item.snapshot, item.names, computed
            ),
            r_client=r_client,
            unit_lookup=lambda name, table=item.lookup: table.get(name),
            pairing_unit=item.pairing,
            unit_names=item.unit_names,
        )
        if item.snapshot.scope_stop:
            stage_id = item.plan.stages[0].id if item.plan.stages else None
            outcome = RunOutcome(
                status="stopped",
                run_summary="stopped",
                summary_check=stage_id,
                summary_code=REFERENCE_MISSING,
                calculated=None,
                reported=None,
                stop_code=REFERENCE_MISSING,
                stop_stage=stage_id,
                stop_detail=item.snapshot.scope_stop,
            )
            computed[item.row_id] = _Computed(
                attempt_id=item.attempt_id,
                calculated=None,
                reported=None,
                stopped=True,
            )
            outcomes.append((item, outcome))
            continue
        try:
            outcome = run_plan(item.plan, ctx)
        except CalculationCallRefused as exc:
            raise _abort(refuse_call(exc), item.row_id) from exc
        except PlanRefused as exc:
            raise _abort(refuse_plan(exc), item.row_id) from exc
        computed[item.row_id] = _Computed(
            attempt_id=item.attempt_id,
            calculated=outcome.calculated,
            reported=outcome.reported,
            stopped=outcome.stopped,
        )
        outcomes.append((item, outcome))

    locked_rows: Dict[UUID, ResultEntry] = {}
    for item, _outcome in outcomes:
        locked = db.execute(
            select(ResultEntry).where(ResultEntry.id == item.row_id).with_for_update()
        ).scalar_one()
        db.refresh(locked)
        fresh_rule = db.execute(
            select(AnalysisAnalyte).where(
                AnalysisAnalyte.analysis_id == item.analysis_id,
                AnalysisAnalyte.analyte_id == item.analyte_id,
            )
        ).scalar_one()
        db.refresh(fresh_rule)
        if (
            _snapshot(db, locked, fresh_rule, item.refs, item.run_id, item.supplied_run_id)
            != item.snapshot
        ):
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "calculation_inputs_changed",
                    "message": "A row, its configuration, or a value it reads changed while the run was "
                    "calculated. Nothing was written. Calculate again.",
                    "result_entry_id": str(item.row_id),
                },
            )
        if locked.test.lims_run_id and db.get(LimsRun, locked.test.lims_run_id) is not None:
            run = db.get(LimsRun, item.run_id)
            if run is not None and run.status == LimsRunStatus.published:
                db.rollback()
                raise _abort(
                    refuse("run_published", "This LIMS run is published. Its rows are not calculated again."),
                    item.row_id,
                )
        locked_rows[item.row_id] = locked

    written: List[Tuple[CalculationAttempt, ResultEntry]] = []
    try:
        for item, outcome in outcomes:
            attempt = CalculationAttempt(
                id=item.attempt_id,
                result_entry_id=item.row_id,
                test_id=item.test_id,
                analyte_id=item.analyte_id,
                lims_run_id=item.run_id,
                analysis_id=item.analysis_id,
                lock_hash=lock_hash,
                built_image_digest=digest,
                configuration_name=item.configuration_name,
                configuration_version=item.configuration_version,
                analysis_version=item.snapshot.analysis_version,
                created_by=user.id,
                **attempt_columns(outcome),
            )
            db.add(attempt)
            db.flush()
            locked = locked_rows[item.row_id]
            with calculation_write(db):
                locked.calculated_result = outcome.calculated
                locked.reported_result = outcome.reported
                locked.calculation_attempt_id = attempt.id
                locked.modified_by = user.id
            written.append((attempt, locked))
        db.commit()
    except Exception:
        db.rollback()
        raise
    for attempt, locked in written:
        db.refresh(attempt)
        db.refresh(locked)
    return written


def calculate_row(
    db: Session,
    user: User,
    run_id: UUID,
    row_id: UUID,
    r_client: Any,
    supplied_run_id: Optional[str] = None,
) -> Tuple[CalculationAttempt, ResultEntry]:
    """Run the active configuration on one row. See the module docstring."""
    service = ResultEntryService(db, user.id)
    row = service.get_row(run_id, row_id)
    run = _check_row(db, service, row)
    rule = _active_rule(db, run.analysis_id, row.analyte_id)
    require_released(db, run.analysis_id)
    prepared = _prepare_row(db, run, row, rule, supplied_run_id)
    return _compute_and_write(db, user, r_client, [prepared])[0]


def calculate_run(
    db: Session, user: User, run_id: UUID, r_client: Any, supplied_run_id: Optional[str] = None
) -> Dict[str, Any]:
    """Compute every eligible row of the run, then write them in one transaction.

    A row with no active configuration, a knocked-out row, and a row that
    already has a calculation are skipped. A refusal of a row that would be
    calculated, including an R refusal that is not a timeout, writes nothing
    for the run.
    """
    from app.core.rbac import validate_client_access
    from models.entry import Entry
    from models.project import Project
    from models.sample import Sample
    from models.test import Test

    run = db.get(LimsRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="LIMS run not found")
    if run.status == LimsRunStatus.published:
        raise refuse("run_published", "This LIMS run is published. Its rows are not calculated again.")
    if run.analysis_id is None:
        raise refuse("run_has_no_analysis", "This LIMS run has no analysis, so it has no calculation.")
    client_ids = db.execute(
        select(Project.client_id)
        .join(Sample, Sample.project_id == Project.id)
        .join(Test, Test.sample_id == Sample.id)
        .join(ResultEntry, ResultEntry.test_id == Test.id)
        .join(Entry, Entry.id == ResultEntry.entry_id)
        .where(Entry.lims_run_id == run_id)
        .distinct()
    ).scalars()
    for client_id in client_ids:
        validate_client_access(user, client_id)

    rules = {
        rule.analyte_id: rule
        for rule in db.execute(
            select(AnalysisAnalyte).where(AnalysisAnalyte.analysis_id == run.analysis_id)
        ).scalars()
    }
    prepared: List[_Prepared] = []
    skipped: List[Dict[str, Any]] = []
    shared_reads = load_run_reads(db, run_id)
    for row in _run_rows(db, run_id):
        if row.knocked_out:
            skipped.append({"result_entry_id": row.id, "reason": "row_knocked_out"})
            continue
        rule = rules.get(row.analyte_id)
        if rule is None or rule.calculation_config is None or rule.calculation_config_state != STATE_ACTIVE:
            skipped.append({"result_entry_id": row.id, "reason": "no_active_configuration"})
            continue
        if row.calculation_attempt_id is not None:
            skipped.append({"result_entry_id": row.id, "reason": "already_calculated"})
            continue
        if not prepared:
            require_released(db, run.analysis_id)
        try:
            reads = shared_reads if row.test.lims_run_id == run_id else None
            prepared.append(_prepare_row(db, run, row, rule, supplied_run_id, reads))
        except HTTPException as exc:
            raise _abort(exc, row.id) from exc

    if not prepared:
        return {
            "r_checked": False,
            "lock_hash": None,
            "built_image_digest": None,
            "written": [],
            "skipped": skipped,
        }
    written = _compute_and_write(db, user, r_client, prepared)
    return {
        "r_checked": any(uses_r(item.plan) for item in prepared),
        "lock_hash": written[0][0].lock_hash if written else None,
        "built_image_digest": written[0][0].built_image_digest if written else None,
        "written": [
            {
                "result_entry_id": attempt.result_entry_id,
                "attempt_id": attempt.id,
                "status": attempt.status,
                "stop_code": attempt.stop_code,
                "stop_detail": attempt.stop_detail,
                "calculated_result": row.calculated_result,
                "reported_result": row.reported_result,
            }
            for attempt, row in written
        ],
        "skipped": skipped,
    }


def attempt_columns(outcome: RunOutcome) -> Dict[str, Any]:
    return {
        "status": outcome.status,
        "stop_code": outcome.stop_code,
        "stop_stage": outcome.stop_stage,
        "stop_detail": outcome.stop_detail,
        "formula_error": outcome.formula_error,
        "run_summary": outcome.run_summary,
        "summary_check": outcome.summary_check,
        "summary_code": outcome.summary_code,
        "function_versions": outcome.function_versions,
        "formula_versions": outcome.formula_versions,
        "inputs_read": outcome.inputs_read,
        "values_used": outcome.values_used,
        "knocked_out_points": outcome.knocked_out_points,
        "flags": outcome.flags,
        "stages": outcome.stages,
        "calculated_result": outcome.calculated,
        "reported_result": outcome.reported,
        "result_note": outcome.result_note,
    }


def list_attempts(db: Session, run_id: UUID, row_id: UUID, user: User) -> List[CalculationAttempt]:
    row = ResultEntryService(db, user.id).get_row(run_id, row_id)
    return list(
        db.execute(
            select(CalculationAttempt)
            .where(CalculationAttempt.result_entry_id == row.id)
            .order_by(CalculationAttempt.created_at, CalculationAttempt.id)
        ).scalars()
    )
