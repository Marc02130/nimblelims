"""Same-run reads for a LIMS-run calculation (calculations S10, CALC-REQ-50, 52).

The run is ``tests.lims_run_id`` on the row being calculated. A caller-supplied
run id is not the scope. These reads do not write the entry, the field value,
or ``lims_run_data``.

OQ-CALC-40 is open. A reference that does not name the replicate or the
average, and matches more than one row, stays ``reference_ambiguous``. This
module does not choose a row.

OQ-CALC-41 is open. Same-run scope is not a new row-level policy. The query
filters to the derived run, and the caller's session keeps the shipped
policies.

A binding's ``match`` selects the sample by name, by QC type code, by
parent, or by a combination (Marc, 2026-12-01). The QC type code is any
``list_entries.code``. ``spike`` and ``duplicate`` are examples. ``parent`` ``child`` is a
sample whose ``parent_sample_id`` is the sample being calculated.
``same_parent`` is a different sample that shares that parent. ``samples.name``
stays unique. With no match, the read is the Test's own sample.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.services.calculation_config import BINDING_RUN_FIELD
from app.services.calculation_runner import InputRead, ReadStop
from models.entry import Entry, EntryFieldValue
from models.field_definition import FieldDefinition
from models.list import ListEntry
from models.sample import Sample

REFERENCE_MISSING = "reference_missing"
REFERENCE_AMBIGUOUS = "reference_ambiguous"

SCOPE_STOP = (
    "The request named a different LIMS run. This calculation reads only the run "
    "on the Test, and no value was read."
)

_ENTRY_TYPES = ("experiment_data", "experiment_sample_data")
_MISSING_TEXT = frozenset({"", "N/A"})


@dataclass(frozen=True)
class FieldCell:
    """One entry-field value already stored on the derived run."""

    record_id: UUID
    entry_id: UUID
    entry_name: str
    entry_type: str
    field_name: str
    sample_id: Optional[UUID]
    sample_name: Optional[str]
    qc_code: Optional[str]
    parent_sample_id: Optional[UUID]
    project_id: Optional[UUID]
    row_key: Optional[str]
    text: Optional[str]


@dataclass(frozen=True)
class DataToken:
    """One top-level ``lims_run_data.row_data`` value. Nested values are not stored."""

    type_name: str
    text: Optional[str]


@dataclass(frozen=True)
class DataRow:
    """One instrument row on the derived run, with each top-level key."""

    id: UUID
    sample_id: Optional[UUID]
    sample_name: Optional[str]
    qc_code: Optional[str]
    parent_sample_id: Optional[UUID]
    well_position: Optional[str]
    project_id: Optional[UUID]
    tokens: Tuple[Tuple[str, DataToken], ...]


@dataclass(frozen=True)
class RunReads:
    """Everything a same-run field read can see. Loaded once per calculation run."""

    fields: Tuple[FieldCell, ...]
    rows: Tuple[DataRow, ...]


def scope_stop(derived_run_id: UUID, path_run_id: UUID, supplied_run_id: Optional[str]) -> Optional[str]:
    """A supplied run id that is not the Test's run. None when the scope is the Test's run."""
    if path_run_id != derived_run_id:
        return SCOPE_STOP
    if supplied_run_id is None:
        return None
    if str(supplied_run_id).strip() != str(derived_run_id):
        return SCOPE_STOP
    return None


def _number_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    try:
        number = Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not number.is_finite():
        return None
    rendered = format(number, "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _entry_text(value_text: Optional[str], value_number: Any) -> Optional[str]:
    """A decimal string from an entry cell. Empty, ``N/A``, and non-numeric cells are unread."""
    if value_text is not None:
        if value_text in _MISSING_TEXT:
            return None
        return value_text
    return _number_text(value_number)


def load_run_reads(db: Session, run_id: UUID) -> RunReads:
    """Entry cells and instrument rows whose LIMS run id is the derived run.

    An entry that has only an experiment id is not here. ``experiment_details``
    is not read.
    """
    found = db.execute(
        select(
            EntryFieldValue.id,
            EntryFieldValue.entry_id,
            EntryFieldValue.sample_id,
            EntryFieldValue.row_key,
            EntryFieldValue.value_text,
            EntryFieldValue.value_number,
            Entry.entry_type,
            Entry.name,
            FieldDefinition.name,
            Sample.name,
            Sample.project_id,
            Sample.parent_sample_id,
            ListEntry.code,
        )
        .join(Entry, Entry.id == EntryFieldValue.entry_id)
        .join(FieldDefinition, FieldDefinition.id == EntryFieldValue.field_definition_id)
        .outerjoin(Sample, Sample.id == EntryFieldValue.sample_id)
        .outerjoin(ListEntry, ListEntry.id == Sample.qc_type)
        .where(Entry.lims_run_id == run_id, Entry.entry_type.in_(_ENTRY_TYPES))
        .order_by(EntryFieldValue.id)
    ).all()
    fields = tuple(
        FieldCell(
            record_id=record_id,
            entry_id=entry_id,
            entry_name=entry_name,
            entry_type=entry_type,
            field_name=field_name,
            sample_id=sample_id,
            sample_name=sample_name,
            qc_code=qc_code,
            parent_sample_id=parent_id,
            project_id=project_id,
            row_key=row_key,
            text=_entry_text(value_text, value_number),
        )
        for (
            record_id,
            entry_id,
            sample_id,
            row_key,
            value_text,
            value_number,
            entry_type,
            entry_name,
            field_name,
            sample_name,
            project_id,
            parent_id,
            qc_code,
        ) in found
    )
    raw_rows = db.execute(
        text(
            """
            SELECT d.id, d.sample_id, d.well_position, s.project_id, s.name, s.parent_sample_id, q.code,
                   e.key, jsonb_typeof(e.value),
                   CASE
                       WHEN jsonb_typeof(e.value) IN ('object', 'array') THEN NULL
                       ELSE e.value #>> '{}'
                   END
            FROM lims_run_data d
            LEFT JOIN samples s ON s.id = d.sample_id
            LEFT JOIN list_entries q ON q.id = s.qc_type
            CROSS JOIN LATERAL jsonb_each(d.row_data) AS e(key, value)
            WHERE d.lims_run_id = :run_id
            ORDER BY d.id, e.key
            """
        ),
        {"run_id": run_id},
    ).all()
    grouped: Dict[UUID, Dict[str, Any]] = {}
    order: List[UUID] = []
    for row_id, sample_id, well, project_id, sample_name, parent_id, qc_code, key, type_name, token_text in raw_rows:
        if row_id not in grouped:
            grouped[row_id] = {
                "sample_id": sample_id,
                "sample_name": sample_name,
                "qc_code": qc_code,
                "parent_sample_id": parent_id,
                "well": well,
                "project_id": project_id,
                "tokens": [],
            }
            order.append(row_id)
        grouped[row_id]["tokens"].append((key, DataToken(type_name, token_text)))
    rows = tuple(
        DataRow(
            id=row_id,
            sample_id=grouped[row_id]["sample_id"],
            sample_name=grouped[row_id]["sample_name"],
            qc_code=grouped[row_id]["qc_code"],
            parent_sample_id=grouped[row_id]["parent_sample_id"],
            well_position=grouped[row_id]["well"],
            project_id=grouped[row_id]["project_id"],
            tokens=tuple(grouped[row_id]["tokens"]),
        )
        for row_id in order
    )
    return RunReads(fields=fields, rows=rows)


def _missing(field_name: str) -> ReadStop:
    return ReadStop(
        REFERENCE_MISSING,
        f"No value for {field_name} was found on this LIMS run.",
    )


def _ambiguous(field_name: str, count: int) -> ReadStop:
    return ReadStop(
        REFERENCE_AMBIGUOUS,
        f"{field_name} has {count} values on this LIMS run. "
        "A calculation can read it only when there is exactly one.",
    )


def _match_criteria(binding: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    match = binding.get("match")
    if not isinstance(match, Mapping) or not match:
        return None
    return match


def _sample_selected(
    sample_id: Optional[UUID],
    sample_name: Optional[str],
    qc_code: Optional[str],
    parent_sample_id: Optional[UUID],
    criteria: Mapping[str, Any],
    test_id: Optional[UUID],
    test_name: Optional[str],
    test_parent_id: Optional[UUID],
) -> bool:
    """True when the sample meets every criterion the binding named.

    A parent match never selects the sample being calculated. ``child`` is a
    direct child. ``same_parent`` needs a parent, and a missing parent is not
    shared.
    """
    by_name = criteria.get("sample_name") is True
    qc_type = criteria.get("qc_type")
    by_qc = isinstance(qc_type, str)
    parent = criteria.get("parent")
    by_parent = isinstance(parent, str)
    if by_name and sample_name != test_name:
        return False
    if by_qc and qc_code != qc_type:
        return False
    if by_parent:
        if sample_id is None or sample_id == test_id:
            return False
        if parent == "child":
            if parent_sample_id != test_id:
                return False
        elif parent == "same_parent":
            if test_parent_id is None or parent_sample_id != test_parent_id:
                return False
        else:
            return False
    return by_name or by_qc or by_parent


def _one(field_name: str, chosen: Sequence[Any]) -> None:
    if not chosen:
        raise _missing(field_name)
    if len(chosen) > 1:
        raise _ambiguous(field_name, len(chosen))


def _read_entry_field(
    binding: Mapping[str, Any],
    reads: RunReads,
    sample_id: Optional[UUID],
    sample_name: Optional[str],
    parent_sample_id: Optional[UUID],
    project_id: Optional[UUID],
    derived_run_id: UUID,
) -> InputRead:
    field_name = str(binding.get("field_name"))
    entry_type = str(binding.get("entry_type"))
    criteria = _match_criteria(binding)
    pool = [cell for cell in reads.fields if cell.entry_type == entry_type and cell.field_name == field_name]
    if criteria is None and entry_type == "experiment_data":
        named = [cell for cell in pool if cell.sample_id == sample_id]
        pool = named if named else [cell for cell in pool if cell.sample_id is None]
    elif criteria is None:
        pool = [cell for cell in pool if cell.sample_id == sample_id]
    else:
        pool = [
            cell
            for cell in pool
            if cell.project_id == project_id
            and _sample_selected(
                cell.sample_id,
                cell.sample_name,
                cell.qc_code,
                cell.parent_sample_id,
                criteria,
                sample_id,
                sample_name,
                parent_sample_id,
            )
        ]
    _one(field_name, pool)
    cell = pool[0]
    if cell.text is None:
        raise _missing(field_name)
    return InputRead(
        cell.text,
        sources=(
            {
                "kind": BINDING_RUN_FIELD,
                "entry_type": cell.entry_type,
                "entry_id": str(cell.entry_id),
                "entry_name": cell.entry_name,
                "record_id": str(cell.record_id),
                "field": field_name,
                "value": cell.text,
                "lims_run_id": str(derived_run_id),
            },
        ),
    )


def _token_text(token: DataToken) -> Optional[str]:
    """The decimal text of a top-level value. A nested value, a boolean, null, ``N/A``, and blank are unread."""
    if token.type_name == "string":
        if token.text in _MISSING_TEXT or token.text is None:
            return None
        return token.text
    if token.type_name == "number":
        return token.text
    return None


def _read_row_data(
    binding: Mapping[str, Any],
    reads: RunReads,
    sample_id: Optional[UUID],
    sample_name: Optional[str],
    parent_sample_id: Optional[UUID],
    project_id: Optional[UUID],
    derived_run_id: UUID,
) -> InputRead:
    field_name = str(binding.get("field_name"))
    if "." in field_name:
        raise ReadStop(REFERENCE_MISSING, f"{field_name} is a dotted path. A nested key of row_data is not read.")
    criteria = _match_criteria(binding)
    chosen: List[DataRow] = []
    for row in reads.rows:
        if row.project_id != project_id:
            continue
        tokens = dict(row.tokens)
        if field_name not in tokens:
            continue
        if criteria is None:
            if row.sample_id != sample_id:
                continue
        elif not _sample_selected(
            row.sample_id,
            row.sample_name,
            row.qc_code,
            row.parent_sample_id,
            criteria,
            sample_id,
            sample_name,
            parent_sample_id,
        ):
            continue
        chosen.append(row)
    wells = [row.well_position for row in chosen if row.well_position]
    if len(wells) != len(set(wells)):
        raise _ambiguous(field_name, len(chosen))
    _one(field_name, chosen)
    row = chosen[0]
    text_value = _token_text(dict(row.tokens)[field_name])
    if text_value is None:
        raise _missing(field_name)
    return InputRead(
        text_value,
        sources=(
            {
                "kind": BINDING_RUN_FIELD,
                "entry_type": "lims_run_data",
                "record_id": str(row.id),
                "field": field_name,
                "value": text_value,
                "lims_run_id": str(derived_run_id),
            },
        ),
    )


def read_run_field(
    binding: Mapping[str, Any],
    reads: RunReads,
    sample_id: Optional[UUID],
    sample_name: Optional[str],
    parent_sample_id: Optional[UUID],
    project_id: Optional[UUID],
    derived_run_id: UUID,
) -> InputRead:
    """Read one ``run_field`` that is not the row's own raw value."""
    if binding.get("entry_type") == "lims_run_data":
        return _read_row_data(
            binding, reads, sample_id, sample_name, parent_sample_id, project_id, derived_run_id
        )
    return _read_entry_field(
        binding, reads, sample_id, sample_name, parent_sample_id, project_id, derived_run_id
    )
