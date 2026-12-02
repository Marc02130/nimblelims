# UAT: calculations S11, configured thresholds and qualified values

**Scope:** CALC-REQ-20, 57, 10, 11, 13, 15, and 16. A cutoff declares its type. Past either end, calculated keeps the calculated value, reported is `<` or `>` only, and the result qualifier says below or above plus the cutoff's kind and label. Every bound is a decimal string in the configuration.

**Branch:** `calculations`. Do not merge to `main` from this slice alone.

**KATs:** none new. S11 adds no catalog function. See [manuals/calculation-qualified-s11.md](../manuals/calculation-qualified-s11.md).

**Terms:** a stage output is a calculated value, not a result. It becomes a result only when the experiment is published (S13).

**Out of scope:** knockout and recompute (S12), publishing (S13), the calculations screen (S15), the audit trail (#25), the constants table (#258), limits (#259). OQ-CALC-49, OQ-CALC-4, and OQ-CALC-33 stay open.

## Setup

1. Check out `calculations` at the S11 commit.
2. Install `backend/requirements.txt` into a Python 3.12 environment.
3. These tests do not need Docker. They run the builder and the stage runner in process.

## Backend

From `backend/`:

```bash
python -m pytest -q --tb=short tests/test_calculation_qualified_s11.py tests/test_calculation_runner_s9.py
```

`ENVIRONMENT=test`, `ALLOW_INSECURE_DEFAULTS=true`, and `SECRET_KEY=pytest-secret-key-not-for-production` match the CI backend job.

## Cutoffs (CALC-REQ-20, 57)

1. `test_a_low_cutoff_stores_the_qualified_value_and_is_not_a_stop`: a reading `0.01` past a low cutoff `0.05` keeps calculated `0.01` and writes reported `<`. The result qualifier is `below below_detection (BDL)`. `non_detect` is true. The attempt is completed. The stop code is empty. The code is not `reference_stopped`.
2. `test_a_value_equal_to_a_low_cutoff_is_not_past_it`: a reading `0.05` against `0.05` stays `0.05` in both fields.
3. `test_a_high_cutoff_keeps_the_number_and_reports_the_qualified_value`: a reading `150` past a high cutoff `100` keeps calculated `150` and writes reported `>`. The result qualifier is `above above_range (Above range)`. `non_detect` is false.
4. `test_two_kinds_that_both_show_less_than_stay_distinct`: kind `below_detection` (label `BDL`) and kind `below_range` (label `Below range`) both keep calculated `0.01` and reported `<`. The result qualifiers differ.
5. `test_a_missing_input_is_not_given_a_cutoff`: an empty reading writes nothing. The note is `result_not_produced`. No cutoff kind is stored. What a missing input produces stays open (OQ-CALC-49).
6. `test_an_inverse_below_the_declared_low_cutoff_is_stored_and_not_a_stop`: a response past the low calibrator mean computes no number. Calculated stays empty. Reported is `<`. The result qualifier is `below below_range (Below range)`. The following stage is skipped. No R call is made. No number is invented.
7. `test_an_inverse_past_the_high_end_leaves_calculated_empty`: no number was computed, so calculated stays empty and reported is `>`. The result qualifier is `above above_range (Above range)`. `non_detect` is false.
8. `test_a_cutoff_with_no_type_cannot_be_activated_or_run`: the code is `cutoff_type_missing` from the builder and from the runner. Activate uses the builder, so the configuration cannot be activated.
9. `test_a_low_cutoff_above_the_high_cutoff_is_refused`: the code is `cutoff_order`.
10. `test_the_activation_review_shows_a_cutoff_change_and_says_which_end_is_a_non_detect`: the diff lists the cutoff. The low text says it is a non-detect. The high text says it is not.

## Bounds (CALC-REQ-10, 11, 13, 15, 16)

11. `test_a_result_limit_is_the_bound_in_the_configuration`: bound `0.5` passes a value `0.5` and writes `fail` for `0.6`. `values_used` holds the direct string `0.5`.
12. `test_a_missing_limit_gives_no_pass_and_the_declared_flag`: an empty limit field sets `limit_missing` and writes no verdict.
13. `test_a_maximum_dilution_comes_from_the_configuration_when_an_input_is_missing`: dilution `5000` passes a bound `5000` and writes `fail` against a bound `500`. When the dilution is empty, `values_used` still holds `5000`, the verdict is empty, and the attempt has no `dose_unknown` field.
14. `test_absolute_correlation_and_point_count_use_the_bound_values`: `-0.98` with absolute comparison passes a bound `0.980`. `-0.97995` writes `fail`. A count `3` passes a bound `3`. A count `2` writes `fail`. No point is knocked out.
15. `test_a_required_paired_input_with_nothing_bound_cannot_be_activated`: `paired_input` `nominal_spike` with that input unbound is `paired_input_missing`, and the message says the pairing is missing.
16. `test_the_paired_nominal_is_the_value_bound_in_the_configuration`: nominal `0.05` gives recovery `100`. Nominal `0.1` does not.
17. `test_a_percent_threshold_is_the_bound_in_the_configuration`: a bound equal to the computed percent passes. A bound `0` writes `fail`.
18. `test_no_threshold_number_is_built_into_the_runner_or_the_builder`: the runner and the builder contain no float literal and none of the parked constant names.

## Open

- OQ-CALC-49: what a missing input produces. The empty reading above is the existing miss, not a cutoff.
- OQ-CALC-4: who may knock out a calibrator, and on what basis. This UAT knocks nothing out.
- OQ-CALC-33: whether a bound used when the dose is unknown is recorded on the attempt. This UAT does not add that record and does not forbid the direct value already listed in `values_used`.
- How a later step uses a value past a limit waits on #259. The formula binds the value `limit_compare` receives. Calculations still read raw values.
