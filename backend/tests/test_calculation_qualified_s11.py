"""Calculations S11: configured cutoffs and directly bound checks.

CALC-REQ-20 and 57 (a cutoff has a type; a low cutoff stores ``<``; a high
cutoff stores ``>``; a missing input is not given a cutoff), 10 (a result
limit), 11 (a maximum dilution, including when an input is missing), 13
(absolute correlation and a point count), 15 (a required paired input), 16
(a percent threshold). No number is written in the runner. Knockout is not
built (OQ-CALC-4). A missing input keeps its existing outcome (OQ-CALC-49).
"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Dict, Optional

import pytest

from app.services.calculation_catalog_s5 import replicate_mean_cv
from app.services.calculation_config import ConfigContext, ConfigRefusal, UnitInfo, parse_config
from app.services.calculation_review import cutoff_text, diff_configurations
from app.services.calculation_runner import (
    ATTEMPT_COMPLETED,
    STAGE_QUALIFIED,
    STAGE_SKIPPED,
    InputRead,
    PlanRefused,
    prepare_plan,
    run_plan,
    RunContext,
    RunOutcome,
)
from tests.test_calculation_catalog_r_s3 import StubR

SERVICES = Path(__file__).resolve().parents[1] / "app" / "services"
ME = "33333333-3333-4333-8333-333333333333"
ONE = UnitInfo("55555555-5555-4555-8555-555555555555", "1", "dimensionless")


def context() -> ConfigContext:
    return ConfigContext(
        analyte_id=ME,
        calculation_order=3,
        analyte_orders={},
        units={ONE.id: ONE},
        saved_formulas={},
    )


def field(name: str) -> Dict[str, Any]:
    return {"kind": "run_field", "entry_type": "experiment_sample_data", "field_name": name}


def direct(value: str) -> Dict[str, Any]:
    return {"kind": "direct", "value": value}


def out(stage: str, output: str) -> Dict[str, Any]:
    return {"kind": "stage_output", "stage": stage, "output": output}


def declare(outcome: str = "run_failed", place: Any = 1, **extra: Any) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "outcome": outcome,
        "flag": None,
        "gates": [],
        "precedence_place": place,
    }
    body.update(extra)
    return body


def catalog(
    stage_id: str,
    function: str,
    bindings: Dict[str, Any],
    on_fail: Optional[Dict[str, Any]] = None,
    **extra: Any,
) -> Dict[str, Any]:
    body = {
        "id": stage_id,
        "kind": "catalog_function",
        "function": function,
        "function_version": 1,
        "bindings": bindings,
        "on_fail": on_fail or declare(),
    }
    body.update(extra)
    return body


def cutoff(
    cutoff_id: str,
    cutoff_type: Optional[str],
    value: str,
    kind: str,
    label: str,
    stage: str,
    output: str,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "id": cutoff_id,
        "value": value,
        "kind": kind,
        "label": label,
        "stage": stage,
        "output": output,
    }
    if cutoff_type is not None:
        body["type"] = cutoff_type
    return body


def config(*stages: Dict[str, Any], result: Dict[str, str], cutoffs: Optional[list] = None) -> Dict[str, Any]:
    raw: Dict[str, Any] = {"name": "cfg", "stages": list(stages), "result": result}
    if cutoffs is not None:
        raw["cutoffs"] = cutoffs
    return raw


class Reader:
    def __init__(self, fields: Optional[Dict[str, Any]] = None) -> None:
        self.fields = dict(fields or {})

    def read(self, binding: Dict[str, Any]) -> InputRead:
        name = binding["field_name"]
        return InputRead(self.fields.get(name), sources=({"field": name, "value": self.fields.get(name)},))


def run(raw: Dict[str, Any], reader: Optional[Reader] = None, r: Any = None) -> RunOutcome:
    stored = parse_config(raw, context()).to_json()
    plan = prepare_plan(stored, {})
    ctx = RunContext(reader=reader or Reader(), r_client=r or StubR(), unit_lookup=lambda _name: None)
    return run_plan(plan, ctx)


def limit_stage(
    stage_id: str,
    value: Dict[str, Any],
    limit: Dict[str, Any],
    comparison: str,
    place: int = 1,
    absolute: Optional[str] = None,
) -> Dict[str, Any]:
    bindings = {
        "comparison": direct(comparison),
        "value": value,
        "limit": limit,
    }
    if absolute is not None:
        bindings["absolute"] = direct(absolute)
    return catalog(
        stage_id,
        "limit_compare",
        bindings,
        declare("flag", place, flag="missed", missing_limit_flag="limit_missing"),
    )


# ---- cutoffs (CALC-REQ-20, 25, 49, 57) ---------------------------------------


def test_a_low_cutoff_stores_the_qualified_value_and_is_not_a_stop() -> None:
    raw = config(
        catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[cutoff("bdl", "low", "0.05", "below_detection", "BDL", "copy", "calculated")],
    )
    outcome = run(raw, Reader({"reading": "0.01"}))
    assert outcome.status == ATTEMPT_COMPLETED
    assert outcome.stop_code is None
    assert outcome.calculated == "0.01" and outcome.reported == "<"
    note = outcome.result_note
    assert note is not None
    assert note["kind"] == "below_detection" and note["label"] == "BDL"
    assert note["qualifier"] == "<" and note["non_detect"] is True
    assert note["result_qualifier"] == "below below_detection (BDL)"
    assert note["limit"] == "0.05"
    assert "detection limit" not in note["result_qualifier"]
    assert note["code"] != "reference_stopped"


def test_a_value_equal_to_a_low_cutoff_is_not_past_it() -> None:
    raw = config(
        catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[cutoff("bdl", "low", "0.05", "below_detection", "BDL", "copy", "calculated")],
    )
    outcome = run(raw, Reader({"reading": "0.05"}))
    assert outcome.calculated == "0.05" and outcome.reported == "0.05"
    assert outcome.result_note is None


def test_a_high_cutoff_keeps_the_number_and_reports_the_qualified_value() -> None:
    raw = config(
        catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[cutoff("above", "high", "100", "above_range", "Above range", "copy", "calculated")],
    )
    outcome = run(raw, Reader({"reading": "150"}))
    assert outcome.status == ATTEMPT_COMPLETED and outcome.stop_code is None
    assert outcome.calculated == "150" and outcome.reported == ">"
    note = outcome.result_note
    assert note is not None
    assert note["kind"] == "above_range" and note["non_detect"] is False
    assert note["qualifier"] == ">"
    assert note["result_qualifier"] == "above above_range (Above range)"
    assert note["limit"] == "100"
    assert "reporting limit" not in note["result_qualifier"]


def test_two_kinds_that_both_show_less_than_stay_distinct() -> None:
    def one(kind: str, label: str, output: str) -> RunOutcome:
        raw = config(
            catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
            result={"stage": "copy", "output": output},
            cutoffs=[cutoff(kind, "low", "0.05", kind, label, "copy", output)],
        )
        return run(raw, Reader({"reading": "0.01"}))

    first = one("below_detection", "BDL", "calculated")
    second = one("below_range", "Below range", "reported")
    assert first.calculated == second.calculated == "0.01"
    assert first.reported == second.reported == "<"
    assert first.result_note is not None and second.result_note is not None
    assert first.result_note["result_qualifier"] == "below below_detection (BDL)"
    assert second.result_note["result_qualifier"] == "below below_range (Below range)"


def test_a_missing_input_is_not_given_a_cutoff() -> None:
    raw = config(
        catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[cutoff("bdl", "low", "0.05", "below_detection", "BDL", "copy", "calculated")],
    )
    outcome = run(raw, Reader({}))
    assert outcome.calculated is None and outcome.reported is None
    assert outcome.stop_code is None
    note = outcome.result_note
    assert note is not None and note["code"] == "result_not_produced"


def test_an_inverse_below_the_declared_low_cutoff_is_stored_and_not_a_stop() -> None:
    raw = config(
        catalog(
            "inv",
            "inverse_4pl",
            {
                "bottom": direct("0.05"),
                "top": direct("2.5"),
                "slope": direct("1.5"),
                "inflection": direct("40"),
                "response": field("resp"),
                "low_calibrator_mean_response": direct("0.1"),
                "high_calibrator_mean_response": direct("2.4"),
            },
            declare("r_non_finite", "above_list"),
        ),
        catalog("after", "copy_raw", {"value": out("inv", "concentration")}, declare("flag", 2, flag="missing")),
        result={"stage": "inv", "output": "concentration"},
        cutoffs=[cutoff("low_end", "low", "0.02", "below_range", "Below range", "inv", "concentration")],
    )
    stub = StubR()
    outcome = run(raw, Reader({"resp": "0.01"}), stub)
    assert outcome.status == ATTEMPT_COMPLETED and outcome.stop_code is None
    assert outcome.stages[0]["status"] == STAGE_QUALIFIED
    assert outcome.stages[1]["status"] == STAGE_SKIPPED
    assert outcome.calculated is None and outcome.reported == "<"
    assert outcome.result_note is not None and outcome.result_note["non_detect"] is True
    assert outcome.result_note["result_qualifier"] == "below below_range (Below range)"
    assert "0.02" not in (outcome.calculated or "")
    assert stub.calls == []


def test_an_inverse_past_the_high_end_leaves_calculated_empty() -> None:
    raw = config(
        catalog(
            "inv",
            "inverse_4pl",
            {
                "bottom": direct("0.05"),
                "top": direct("2.5"),
                "slope": direct("1.5"),
                "inflection": direct("40"),
                "response": field("resp"),
                "low_calibrator_mean_response": direct("0.1"),
                "high_calibrator_mean_response": direct("2.4"),
            },
            declare("r_non_finite", "above_list"),
        ),
        result={"stage": "inv", "output": "concentration"},
        cutoffs=[cutoff("high_end", "high", "2.4", "above_range", "Above range", "inv", "concentration")],
    )
    outcome = run(raw, Reader({"resp": "3"}), StubR())
    assert outcome.calculated is None and outcome.reported == ">"
    note = outcome.result_note
    assert note is not None and note["non_detect"] is False
    assert note["result_qualifier"] == "above above_range (Above range)"
    assert "No number was computed" in note["message"]
    assert "2.4" not in (outcome.calculated or "") and outcome.reported == ">"


def test_a_cutoff_with_no_type_cannot_be_activated_or_run() -> None:
    raw = config(
        catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[cutoff("bdl", None, "0.05", "below_detection", "BDL", "copy", "calculated")],
    )
    with pytest.raises(ConfigRefusal) as refused:
        parse_config(raw, context())
    assert refused.value.code == "cutoff_type_missing"
    with pytest.raises(PlanRefused) as planned:
        prepare_plan(raw, {})
    assert planned.value.code == "cutoff_type_missing"


def test_a_low_cutoff_above_the_high_cutoff_is_refused() -> None:
    raw = config(
        catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing")),
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[
            cutoff("bdl", "low", "10", "below_detection", "BDL", "copy", "calculated"),
            cutoff("above", "high", "1", "above_range", "Above range", "copy", "calculated"),
        ],
    )
    with pytest.raises(ConfigRefusal) as refused:
        parse_config(raw, context())
    assert refused.value.code == "cutoff_order"


def test_the_activation_review_shows_a_cutoff_change_and_says_which_end_is_a_non_detect() -> None:
    stage = catalog("copy", "copy_raw", {"value": field("reading")}, declare("flag", flag="missing"))
    old = config(stage, result={"stage": "copy", "output": "calculated"})
    new = config(
        stage,
        result={"stage": "copy", "output": "calculated"},
        cutoffs=[cutoff("bdl", "low", "0.05", "below_detection", "BDL", "copy", "calculated")],
    )
    changes = diff_configurations(
        old, new, old_order=1, new_order=1, old_saved_texts={}, new_saved_texts={}, units={}, analytes={}
    )
    listed = [change for change in changes if change["category"] == "cutoff"]
    assert len(listed) == 1 and listed[0]["old"] == [] and listed[0]["new"][0]["kind"] == "below_detection"
    text = cutoff_text(new["cutoffs"][0])
    assert "kind below_detection (BDL)" in text and "non-detect" in text
    high = cutoff_text(cutoff("above", "high", "100", "above_range", "Above range", "copy", "calculated"))
    assert "not a non-detect" in high


# ---- directly bound checks (CALC-REQ-10, 11, 13, 15, 16) --------------------


def test_a_result_limit_is_the_bound_in_the_configuration() -> None:
    def compared(bound: str, value: str) -> RunOutcome:
        raw = config(
            limit_stage("check", direct(value), direct(bound), "at_most"),
            result={"stage": "check", "output": "verdict"},
        )
        return run(raw)

    assert compared("0.5", "0.5").calculated == "pass"
    assert compared("0.5", "0.6").calculated == "fail"
    used = compared("0.5", "0.5").values_used
    assert {"stage": "check", "input": "limit", "kind": "direct", "value": "0.5"} in used


def test_a_missing_limit_gives_no_pass_and_the_declared_flag() -> None:
    raw = config(
        limit_stage("check", direct("0.5"), field("bound"), "at_most"),
        result={"stage": "check", "output": "verdict"},
    )
    outcome = run(raw, Reader({}))
    assert outcome.calculated is None
    assert outcome.flags[0]["flag"] == "limit_missing"
    assert outcome.stages[0].get("outputs") == {}


def test_a_maximum_dilution_comes_from_the_configuration_when_an_input_is_missing() -> None:
    def compared(bound: str, dilution: Optional[str]) -> RunOutcome:
        fields = {} if dilution is None else {"dilution": dilution}
        raw = config(
            limit_stage("check", field("dilution"), direct(bound), "at_most"),
            result={"stage": "check", "output": "verdict"},
        )
        return run(raw, Reader(fields))

    assert compared("5000", "5000").calculated == "pass"
    assert compared("500", "5000").calculated == "fail"
    missing = compared("5000", None)
    assert missing.calculated is None
    assert {"stage": "check", "input": "limit", "kind": "direct", "value": "5000"} in missing.values_used
    dumped = json.dumps(missing.to_json())
    assert "dose_unknown" not in dumped
    assert missing.stages[0].get("outputs") == {}


def test_absolute_correlation_and_point_count_use_the_bound_values() -> None:
    def compared(value: str, bound: str, absolute: Optional[str] = None) -> Optional[str]:
        raw = config(
            limit_stage("check", direct(value), direct(bound), "at_least", absolute=absolute),
            result={"stage": "check", "output": "verdict"},
        )
        return run(raw).calculated

    assert compared("-0.98", "0.980", "1") == "pass"
    assert compared("-0.97995", "0.980", "1") == "fail"
    assert compared("3", "3") == "pass"
    assert compared("2", "3") == "fail"
    counted = run(
        config(
            limit_stage("check", direct("3"), direct("3"), "at_least"),
            result={"stage": "check", "output": "verdict"},
        )
    )
    assert counted.knocked_out_points == []


def test_a_required_paired_input_with_nothing_bound_cannot_be_activated() -> None:
    raw = config(
        catalog(
            "spike",
            "spike_recovery",
            {"spiked": direct("0.06"), "unspiked": direct("0.01")},
            declare(),
            paired_input="nominal_spike",
        ),
        result={"stage": "spike", "output": "recovery"},
    )
    with pytest.raises(ConfigRefusal) as refused:
        parse_config(raw, context())
    assert refused.value.code == "paired_input_missing"
    assert "missing pairing" in refused.value.message


def test_the_paired_nominal_is_the_value_bound_in_the_configuration() -> None:
    def recovery(nominal: str) -> Optional[str]:
        raw = config(
            catalog(
                "spike",
                "spike_recovery",
                {
                    "spiked": direct("0.06"),
                    "unspiked": direct("0.01"),
                    "nominal_spike": direct(nominal),
                },
                declare(),
                paired_input="nominal_spike",
            ),
            result={"stage": "spike", "output": "recovery"},
        )
        return run(raw).calculated

    assert recovery("0.05") == "100"
    assert recovery("0.1") != "100"


def test_a_percent_threshold_is_the_bound_in_the_configuration() -> None:
    percent = replicate_mean_cv(["1", "3"]).outputs["percent_cv"]

    def compared(bound: str) -> Optional[str]:
        raw = config(
            catalog(
                "cv",
                "replicate_mean_cv",
                {"replicates": field("reps")},
                declare("flag", flag="replicate_missing"),
            ),
            limit_stage("check", out("cv", "percent_cv"), direct(bound), "at_most", place=2),
            result={"stage": "check", "output": "verdict"},
        )
        return run(raw, Reader({"reps": ["1", "3"]})).calculated

    assert compared(percent) == "pass"
    assert compared("0") == "fail"


def test_no_threshold_number_is_built_into_the_runner_or_the_builder() -> None:
    banned = (
        "dose_unknown",
        "abs_correlation_min",
        "percent_cv_max",
        "min_point_count",
        "endotoxin_limit",
        "max_valid_dilution",
        "onset_cutoff",
    )
    for name in ("calculation_runner.py", "calculation_config.py"):
        source = (SERVICES / name).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                pytest.fail(f"{name} has the float literal {node.value}")
        for identifier in banned:
            assert identifier not in source, (name, identifier)
