# UAT: calculations S10, same-run reads

**Scope:** CALC-REQ-50 and CALC-REQ-52. A calculation reads values already stored on the LIMS run of the Test (`tests.lims_run_id`). A different id in `X-Lims-Run-Id` stops `reference_missing` and returns no id and no value. Two matches stop `reference_ambiguous`. `lims_run_data.row_data` is one top-level key. Reads do not write the source. Nothing here writes to `results`.

**Branch:** `calculations`. Do not merge to `main` from this slice alone.

**KATs:** none new. S10 adds no catalog function. See [manuals/calculation-same-run-s10.md](../manuals/calculation-same-run-s10.md).

**Terms:** a stage output is a calculated value, not a result. It becomes a result only when the experiment is published (S13).

**Out of scope:** qualified values and thresholds (S11; see [uat-calculations-s11.md](uat-calculations-s11.md)), recalculation and knockout (S12), publishing (S13), the calculations screen (S15), the audit trail (#25), import on init (#256), the constants table (#258), limits (#259), experiment calculation, and a new row-level policy (OQ-CALC-41 stays open). OQ-CALC-40 stays open: more than one match is `reference_ambiguous`.

## Setup

1. Check out `calculations` at the S10 commit.
2. Install `backend/requirements.txt` into a Python 3.12 environment. The API tests need Docker (testcontainers Postgres).
3. The tests below run against that database. They do not need the Compose stack.

## Backend

From `backend/`:

```bash
python -m pytest -q --tb=short tests/test_calculation_same_run_s10_api.py tests/test_calculation_attempts_s9_api.py tests/test_calculation_runner_s9.py
```

`ENVIRONMENT=test`, `ALLOW_INSECURE_DEFAULTS=true`, and `SECRET_KEY=pytest-secret-key-not-for-production` match the CI backend job.

## Same-run entry fields (CALC-REQ-50)

1. `test_an_entry_field_on_the_same_run_is_read_and_not_written`: an experiment sample data cell on the Test's run is copied to calculated and reported. `inputs_read` names that cell, the field, the value, and the run. The cell's text and `modified_at` are unchanged. No R `/health` call is made.
2. `test_a_second_matching_entry_is_reference_ambiguous`: two cells of the same field for the same sample stop `reference_ambiguous`. The message names the field and "2 values". Calculated is empty. `inputs_read` is empty. The code is not `run_failed`.
3. `test_an_entry_on_another_run_or_only_an_experiment_is_reference_missing`: a cell on another run, a cell on an entry that has only an experiment id, and `experiment_details.content` are not read. The stop is `reference_missing`. The response contains none of those values and not the other cell's id.
4. Matching is the binding's `match`, not a sibling field (Marc, 2026-12-01). `samples.name` stays unique. `test_a_qc_type_match_reads_the_spike_and_not_the_sample_being_calculated`: QC type code `spike` reads the spike's `0.080` and not the sample's `0.010`. `test_a_sample_name_match_reads_that_sample_and_not_a_spike`: `sample_name: true` reads the sample being calculated. `test_sample_name_and_qc_type_together_exclude_a_different_spike`: both together do not read a spike whose name differs, and the stop is `reference_missing`. `test_two_samples_with_the_same_qc_type_are_reference_ambiguous`: two spikes stop `reference_ambiguous` and the message says "2 values". `test_a_child_with_qc_type_spike_is_read_and_not_the_sample_or_an_unrelated_spike`: `parent` `child` and `qc_type` `spike` reads the child's `0.080`. The sample itself, a grandchild, and a spike that is not a child are not read. `test_a_child_duplicate_is_read_and_a_spike_child_is_not`: the same parent match with `qc_type` `duplicate` reads the duplicate child and does not read a spike child. `test_a_sibling_duplicate_is_read_when_the_match_names_duplicate`: `same_parent` with `qc_type` `duplicate` reads the duplicate sibling and does not read a spike sibling. The code is any `list_entries.code`. `test_two_children_with_the_same_qc_type_are_reference_ambiguous`: two such children stop `reference_ambiguous`. `test_a_sibling_that_shares_the_parent_and_qc_type_is_read`: `parent` `same_parent` and `qc_type` `spike` reads the sibling's `0.080`, not the sample and not its child. `test_a_missing_parent_is_not_shared`: two samples with no parent do not match `same_parent`.
5. `test_experiment_data_on_the_samples_row_is_read`: an experiment data cell for the Test's sample on this run is read.

## `lims_run_data.row_data` (CALC-REQ-50)

6. `test_row_data_keeps_a_decimal_string_and_does_not_read_a_nested_key`: the string `"0.050"` is calculated as `0.050`. The nested value is not in the response. `row_data` and `modified_at` are unchanged.
7. `test_a_json_number_is_the_stored_decimal_text`: a JSON number `1.25` is calculated as the text Postgres stored (`1.25`), not a binary float.
8. `test_a_json_number_keeps_a_trailing_zero`: the JSON number `0.050` is stored as `0.050` and calculated as `0.050`. Scientific notation is stored as the number (`1e-2` as `0.01`). Display format is [#292](https://github.com/Marc02130/nimblelims/issues/292), not this slice.
9. `test_a_row_data_value_that_is_not_a_decimal_is_reference_missing_and_not_zero`: `N/A`, `""`, null, `true`, `{}`, and `[]` each stop `reference_missing`. Calculated and reported stay empty. None becomes `0`.
10. `test_a_dotted_path_into_row_data_is_not_read`: field `od.raw` stops `reference_missing`. The message says it is a dotted path. The nested `0.050` is not in the response.
11. `test_two_rows_for_one_well_are_reference_ambiguous`: two rows with well `A1` stop `reference_ambiguous`.
12. `test_a_row_without_the_samples_project_is_not_read`: a row with no sample (no project) is not chosen. The row for the Test sample is.

## Supplied run id (CALC-REQ-52)

13. `test_a_supplied_run_id_that_is_not_the_tests_run_returns_no_id_and_no_value`: header `X-Lims-Run-Id` set to another id stops `reference_missing`. `inputs_read` is empty. The message says the request named a different LIMS run. The value on this run is not in the response. A second calculate is `already_calculated`, so the stop was recorded.
14. `test_a_header_that_names_the_tests_run_still_reads_the_value`: the same header set to the Test's run calculates `0.050`.

## Still true from S9

15. The S9 suite in the command above still passes. A run field that is not on the run is `reference_missing` (HTTP 200), not a refusal before the call. `raw_units_differ` is unchanged for the row's own raw value. A reference to an earlier analyte on the same Test, including one that is not published, is still the S9 reference read.
