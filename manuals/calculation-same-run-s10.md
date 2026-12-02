# Calculations S10: same-run reads

Calculations slice S10 lets a calculation read values that are already stored on the same LIMS run. The run is `tests.lims_run_id` on the Test of the row being calculated. It covers CALC-REQ-50 and CALC-REQ-52. There is no new migration.

Code: `backend/app/services/calculation_same_run.py`. The row calculation in `backend/app/services/calculation_attempt_service.py` calls that reader. `backend/app/services/calculation_config.py` accepts `lims_run_data` as a `run_field` entry type. Both calculate routes in `backend/app/routers/result_entries.py` take the header `X-Lims-Run-Id`. UAT: [UAT_Scripts/uat-calculations-s10.md](../UAT_Scripts/uat-calculations-s10.md). The first write and the attempt are [calculation-configuration-s9.md](calculation-configuration-s9.md).

A stage output is a calculated value, not a result. S10 writes nothing to `results`.

## The run

Before any field is read, the server takes the run from the Test. It does not take the run from a client header.

`POST /v1/lims-runs/{run_id}/result-entries/{row_id}/calculate` and `POST /v1/lims-runs/{run_id}/calculate` still find the row by the run id in the path. That path id is how the row is located. It is not a second scope.

The optional header `X-Lims-Run-Id` is a caller-supplied run id.

- When the header is absent, the Test's run is used.
- When the header equals the Test's run, the Test's run is used. The header does not change the scope.
- When the header names a different run, the row stops with `reference_missing` before any field is read. The attempt is written. `inputs_read` is empty. Calculated and reported are empty. The response has no source id and no value from the other run. The message is: "The request named a different LIMS run. This calculation reads only the run on the Test, and no value was read."

If the path run is not the run on the Test, the same stop applies when the row is still found. A row that is not on the path run is HTTP 404, as in S9.

## What is read

A read does not write the source. An entry cell's text and `modified_at` stay as they were. `lims_run_data.row_data` and its `modified_at` stay as they were.

The row's own raw value is unchanged from S9: entry type `experiment_sample_data`, field `raw_result`, and no `match`. That read uses the row's `raw_result` column. `raw_units_differ` applies only to that binding.

Any other `run_field` is read from the derived run.

| Entry type | What matches |
|------------|----------------|
| `experiment_sample_data` | A cell of that field on an entry of that type, on this run. With no `match`, the cell's sample is the Test's sample. With `match`, the cell's sample is the one the match names, in the same project. |
| `experiment_data` | Cells of that field on this run. With no `match`, cells for the Test's sample are preferred. If there are none, one cell with no sample id is used. With `match`, the cell's sample is the one the match names, in the same project. |
| `lims_run_data` | One top-level key of `row_data`. The row's sample must be in the same project as the Test sample (`sample_id` to `samples.project_id`). With no `match`, `sample_id` must be the Test sample. With `match`, the row's sample is the one the match names, and the project check still applies. |

`match` is optional on the binding (Marc, 2026-12-01). It is an object. At least one of these is required:

- `sample_name: true` means `samples.name` equals the name of the sample being calculated. It is not a name typed into the binding. `samples.name` stays unique.
- `qc_type` is `list_entries.code` on `samples.qc_type`. It is the code, not the display name. Any code on that list is accepted. `spike` and `duplicate` are examples. The match is not limited to `spike`.
- `parent` is `child` or `same_parent` (Marc, 2026-12-01). `child` is a sample whose `parent_sample_id` is the sample being calculated. That is a direct child, not a grandchild. `same_parent` is a different sample with the same `parent_sample_id`. A sample with no parent does not share a parent. A parent match does not select the sample being calculated.

Every key that is present must hold. A child spike is `{"parent": "child", "qc_type": "spike"}`. A child duplicate is `{"parent": "child", "qc_type": "duplicate"}`. A sibling duplicate is `{"parent": "same_parent", "qc_type": "duplicate"}`. A sibling field is not the match. `match_field` is `unknown_field`.

Exactly one match is required.

- No match: `reference_missing`. The message names the field: "No value for {field} was found on this LIMS run."
- More than one match: `reference_ambiguous`. The message names the field and the count: "{field} has {n} values on this LIMS run. A calculation can read it only when there is exactly one."
- One `well_position` with more than one matching `lims_run_data` row: `reference_ambiguous`.

A stop message does not include a record id. A successful read records the source on the attempt in `inputs_read`: the entry type, the record id, the field, the value, and the derived run id. An entry read also records the entry id and the entry name.

An entry that has only an experiment id is not in scope. `experiment_details.content` is not a match. A dotted field name, and any nested key of `row_data`, is not read. The dotted-path message says the field is a dotted path and that a nested key of `row_data` is not read.

A later analyte in calculation order still reads an earlier analyte's calculated or reported value on the same Test, including a row that is not published. That reference is S9. A `lims_run_data` row has no calculation attempt, so it is never `reference_stopped`.

`reference_missing`, `reference_ambiguous`, and `reference_stopped` clear calculated and reported on the row being calculated. They are not `run_failed`. The attempt is recorded. The HTTP status is 200.

## `lims_run_data.row_data`

The field is one top-level key.

- A JSON string is kept as stored. `"0.050"` stays `0.050`. `""` and `N/A` are `reference_missing`.
- A JSON number is the decimal text Postgres stored for that token (`jsonb` `#>> '{}'`). It is not a binary float. A plain decimal keeps its trailing zeros: the number `0.050` is calculated as `0.050`. Scientific notation does not keep its original characters. The number is stored: `1e-2` is stored as `0.01`, and that is correct (Marc, 2026-12-01). Showing `1e-2` is a display format. See [#292](https://github.com/Marc02130/nimblelims/issues/292).
- `null`, a boolean, an object, and an array are `reference_missing`. None of them becomes `0`.

## Open, and not decided here

- OQ-CALC-40 stays open. This slice does not choose a replicate row or an average row. More than one match stays `reference_ambiguous`.
- OQ-CALC-41 stays open. No new row-level policy is added. The query filters to the derived run. The shipped policies stay as they are.
- `samples.name` stays unique (Marc, 2026-12-01). A spike is a different sample. A parent match finds a child of the sample being calculated, or a sample that shares its parent, including one with a QC type code.
- What a later row reads from a row left cleared by a failed recompute set (S12) is not stated. This slice adds no row lock, no computing status, and no read block.

## Out of scope

Qualified values and thresholds are [calculation-qualified-s11.md](calculation-qualified-s11.md). Recompute and knockout (S12). Publish (S13). The calculations screen (S15). The audit trail (#25). Import on init (#256). The constants table (#258). Limits (#259). Experiment calculation and a live process-step read.
