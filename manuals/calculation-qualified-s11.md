# Calculations S11: configured thresholds and qualified values

Calculations slice S11 stores a value that is past a cutoff as a calculated value on the row, and it compares a stage to a number the configuration binds. It covers CALC-REQ-20, 57, 10, 11, 13, 15, and 16. The runner is `backend/app/services/calculation_runner.py`. The builder rules are `backend/app/services/calculation_config.py`. UAT: [UAT_Scripts/uat-calculations-s11.md](../UAT_Scripts/uat-calculations-s11.md). The first write of calculated and reported is [calculation-configuration-s9.md](calculation-configuration-s9.md).

Limits are not part of the calculations work (future issue #259). S11 adds no limits table and no acceptance range. The constants table is not part of this build (future issue #258). A bound is a decimal string in the configuration.

Only the eleven catalog functions are called validated catalog functions. A cutoff is not a catalog function.

## Terms

- A **calculated value** is what a stage outputs. S11 writes the configuration's chosen output to `calculated_result` and `reported_result`. It is still a calculated value, not a result.
- A calculated value becomes a **result** only when the experiment is published (slice S13). S11 writes nothing to `results`.
- A **cutoff** is declared on the configuration. It has a type, `high` or `low`, a decimal limit, a kind name, and a label. The name and the label come from the lab.
- A **non-detect** is a value past a low cutoff. A high cutoff is not a non-detect.

## A cutoff

A configuration may list `cutoffs`. Each item is:

| Field | Meaning |
|-------|---------|
| `id` | A stage-style id, unique in the list. |
| `type` | `low` or `high`. A cutoff with no type is refused (`cutoff_type_missing`) and cannot be activated. |
| `value` | The limit, a decimal string. The runner does not supply a number. |
| `kind` | The stored kind name. |
| `label` | The label the lab shows. |
| `stage`, `output` | The stage output the cutoff applies to. A raw reading configured as an analyte can be that output, for example the `calculated` output of `copy_raw`. |

Two cutoffs of the same type on the same output are refused. A low cutoff whose limit is above the high cutoff on that output is refused (`cutoff_order`).

The activation review lists a cutoff change, and its plain language names the kind, the label, and whether that end is a non-detect.

### What is stored

The cutoff applies to the output the configuration's result pointer names. A value equal to the limit is not past it. Low and high use the same three fields (Marc, 2026-12-02). The storage does not switch by cutoff type.

- **Calculated** holds the calculated value. It is not the limit, and it is not `<` or `>` followed by the limit. A reading `0.01` past a low cutoff `0.05` stays calculated `0.01`. A reading `150` past a high cutoff `100` stays calculated `150`.
- **Reported** holds the symbol only: `<` past a low cutoff, `>` past a high cutoff.
- **Result qualifier** says `below` or `above`, then the cutoff's kind and label, for example `below below_detection (BDL)` or `above above_range (Above range)`. Those words come from the cutoff. They are not fixed as "detection limit" or "reporting limit". The attempt note also keeps the kind, the label, the limit that was compared, and `non_detect`. Only a low cutoff has `non_detect: true`.

The row is written. It is not a stop and it is not `reference_stopped`.

An inverse that is past an end computes no number. There is no calculated value to store, and none is invented. When a cutoff of that type is declared, calculated stays empty, reported is the symbol only, and the result qualifier names that cutoff. When none is declared, both stay empty and the note says no limit is stored.

How a later step uses a value that is past a limit waits on the limits table (#259). This slice does not decide it. A calculation still reads raw values. It does not switch its inputs over to stored calculated values.

Two kinds that both show `<` stay distinct: each result qualifier carries that cutoff's kind and label. The symbol is not the kind.

### A missing input

What a missing input produces is open (OQ-CALC-49). S11 does not give it a cutoff. A `copy_raw` of an empty field still ends with no calculated value, no reported value, and `result_not_produced`.

## Bounds the configuration supplies

None of these numbers is in the runner. Changing the decimal string changes the comparison. A value equal to the bound passes.

| Check | How it is bound |
|-------|-----------------|
| Result limit (CALC-REQ-10) | A `limit_compare` stage. The limit input is a direct decimal string, or a field. No bound gives the stage's missing-limit flag and no verdict. No catalog function computes the limit. |
| Maximum dilution (CALC-REQ-11) | A `limit_compare` stage whose value is the dilution and whose limit is the bound, a direct decimal string. A dilution equal to the bound passes. A miss applies the stage's on-fail outcome. When the dilution field is empty, the bound in `values_used` is still that string. The attempt does not gain a marker for an unknown dose. Whether the attempt should record that bound is open (OQ-CALC-33). This manual does not name a field for that case. |
| Absolute correlation and point count (CALC-REQ-13) | A `limit_compare` stage, `at_least`, with `absolute` `1` when the correlation is negative. The value is the `r` string the fit already produced, or the point count the configuration binds. The runner does not recompute `r`. A miss applies the stage's on-fail outcome. This slice does not knock out a calibrator (OQ-CALC-4). |
| Paired input (CALC-REQ-15) | A stage may name `paired_input`. The name is an input of that stage. If that input is not bound, save and activate are refused (`paired_input_missing`) and the message says the pairing is missing. The nominal is the decimal string bound on that input. |
| Percent (CALC-REQ-16) | `replicate_mean_cv` produces `percent_cv`. A following `limit_compare` stage, `at_most`, binds the threshold as a direct decimal string. A miss applies the stage's on-fail outcome. |

## Not in this slice

Knockout and recompute (S12). Publish (S13). End-to-end fixtures (S14). The calculations screen (S15). The audit trail (#25). The constants table (#258). Acceptance limits (#259).

Still open, and unchanged here: OQ-CALC-49 (what a missing input produces), OQ-CALC-4 (who may knock out a calibrator, and on what basis), OQ-CALC-33 (whether an unknown-dose bound is recorded on the attempt). How a later step uses a value past a limit waits on #259. `limit_compare` does not choose between calculated and reported.
