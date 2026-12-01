"""Invocation typing, bounded locations and unchanged finite admission boundaries."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Model
from awm_adm.engine.errors import ResourceLimit
from awm_adm.runtime.protocol import dumps
from awm_adm.runtime.supervisor import Supervisor
from awm_adm.teaching.compute import Headers, compute
from awm_adm.teaching.coverage import check
from awm_adm.teaching.diagnostics import PreparationError
from awm_adm.teaching.feasibility import PROFILE

from .interaction_support import plan
from .teaching_wire import assessed_reply, covered_reply, native_reply
from .test_representation_repair import checked, mapping
from .test_teaching_format import task

BOOL = {"kind": "bool"}


def prepared(size=257, *, compound=None):
    finite = {"kind": "int", "min": 0, "max": size - 1}
    p = plan(["turn-one"])
    header = {"kind": "function", "params": {"left": finite, "right": finite}, "returns": BOOL}
    if compound:
        record = {"kind": "record", "fields": {"left": finite, "right": finite}}
        if compound == "param":
            header["params"] = {"pair": record}
        else:
            header["returns"] = record
    p["children"][0]["interfaces"] = {"sample.compare": header}
    p["vocabulary"] = {}
    inputs = [{"id": "turn-one", "text": "Compare the supplied pair within the declared bounds."}]
    reply = covered_reply(
        assessed_reply(
            native_reply({"status": "ready", "message": "Prepared", "plan_json": dumps(p).decode()}),
            ["turn-one"],
            temporal=False,
        ),
        inputs,
        temporal=False,
    )
    reply["plan"]["children"][0]["reuse_symbols"] = []
    row = reply["condition_coverage"][0]
    row.update(
        mapping="input",
        input_paths=["left", "right"],
        cases=[
            {"inputs_json": '{"left":0,"right":1}', "result_json": "true"},
            {"inputs_json": '{"right":0,"left":1}', "result_json": "false"},
        ],
    )
    return reply, inputs


def request(reply, inputs):
    return {
        **task(reply),
        "reply_format": reply["profile"],
        "owner_inputs": inputs,
        "representation_profile": PROFILE,
    }


def test_legal_parameters_can_have_more_than_one_carriers_worth_of_input_combinations():
    reply, inputs = prepared()
    # The real preparation compute boundary checks this without constructing a body.
    supervisor = Supervisor()
    try:
        result = supervisor.run(request(reply, inputs))
    finally:
        supervisor.close()
    assert result["reply"]["status"] == "ready" and "failure" not in result
    assert result["representation_assessment"]["input_assignments_lower_bound"] == 66049
    assert result["condition_coverage"]["conditions"] == reply["condition_coverage"]
    assert result["condition_coverage"]["semantic_scope_verified"] is False
    assert result["condition_coverage"]["authority"] == "provider_proposed"


def test_aggregate_work_budget_still_rejects_too_many_individually_valid_inputs():
    reply, inputs = prepared(65536)
    result = compute(request(reply, inputs), Budget())
    assert result["failure"]["code"] == "representation_capacity_exceeded"
    assert result["failure"]["stage"] == "representation"
    assert "plan" not in result


@pytest.mark.parametrize("compound", ["param", "result"])
def test_real_compound_carriers_remain_bounded_before_case_validation(compound):
    reply, inputs = prepared(compound=compound)
    result = compute(request(reply, inputs), Budget())
    assert result["failure"]["stage"] == "types" and "plan" not in result
    reply, _ = prepared(256, compound=compound)
    # Exactly 65,536 is still a legal real record type. Its cases must also match.
    from awm_adm.teaching.provider_format import local_plan

    p = local_plan(reply["plan"], Budget())
    Headers(Model.empty(), p["children"][0]["interfaces"], Budget())


@pytest.mark.parametrize(
    "args", ["[]", "null", "true", "{}", '{"selected":true,"extra":0}', '{"unexpected_PRIVATE":true}']
)
def test_invocation_requires_exact_parameter_names(args):
    row = mapping()
    row["cases"][0]["inputs_json"] = args
    with pytest.raises(PreparationError) as caught:
        checked([row])
    d = caught.value.diagnostic
    assert d["code"] == "invalid_case_arguments"
    assert d["issues"][0]["path"] == ["condition_coverage", 0, "cases", 0, "inputs_json"]
    assert "PRIVATE" not in dumps(d).decode()


@pytest.mark.parametrize("field", ["inputs_json", "result_json"])
@pytest.mark.parametrize(
    "value", ['{"PRIVATE":', '{"PRIVATE":1,"PRIVATE":2}', "NaN", "[" * 34 + "0" + "]" * 34]
)
def test_case_json_errors_have_precise_safe_locations(field, value):
    row = mapping()
    row["cases"][1][field] = value
    with pytest.raises(PreparationError) as caught:
        checked([row])
    d = caught.value.diagnostic
    assert d["code"] == "invalid_case_json"
    assert d["issues"] == [
        {"path": ["condition_coverage", 0, "cases", 1, field], "code": "invalid_case_json"}
    ]
    assert "PRIVATE" not in dumps(d).decode()


@pytest.mark.parametrize("value", [1, "true", None, [True], {"PRIVATE": True}])
@pytest.mark.parametrize("field", ["inputs_json", "result_json"])
def test_wrong_values_are_rejected_without_boolean_coercion_or_value_disclosure(value, field):
    row = mapping()
    row["cases"][0][field] = dumps({"selected": value} if field == "inputs_json" else value).decode()
    with pytest.raises(PreparationError) as caught:
        checked([row])
    d = caught.value.diagnostic
    assert d["code"] == "case_type_mismatch"
    issue = d["issues"][0]
    assert issue["path"] == ["condition_coverage", 0, "cases", 0, field]
    if field == "inputs_json":
        assert issue["parameter_index"] == 0
    else:
        assert "parameter_index" not in issue
    assert "PRIVATE" not in dumps(d).decode()


def test_conflicting_cases_link_both_original_and_conflicting_locations():
    first, second = mapping(), mapping()
    second["cases"][1]["result_json"] = "false"
    with pytest.raises(PreparationError) as caught:
        checked([first, second])
    assert caught.value.diagnostic["issues"] == [
        {
            "path": ["condition_coverage", 1, "cases", 1, "result_json"],
            "code": "indistinguishable_cases",
            "related_path": ["condition_coverage", 0, "cases", 1, "result_json"],
        }
    ]
    assert checked([first, deepcopy(first)])["conditions"] == [first, first]


@pytest.mark.parametrize(
    "field,value,code,suffix",
    [
        ("symbol", "private.absent", "unknown_reference", ["symbol"]),
        ("input_id", "PRIVATE", "unknown_reference", ["input_id"]),
        ("material_id", "PRIVATE", "unknown_material_reference", ["material_id"]),
        ("source_quote", "PRIVATE", "source_quote_mismatch", ["source_quote"]),
        ("input_paths", ["selected", "PRIVATE"], "unknown_input_path", ["input_paths", 1]),
        ("dependencies", ["private.absent"], "unknown_dependency", ["dependencies", 0]),
        ("input_paths", [], "missing_input_mapping", ["input_paths"]),
        ("mapping", "accepted_dependency", "missing_dependency_mapping", ["dependencies"]),
        ("cases", [], "missing_contrast_cases", ["cases"]),
    ],
)
def test_reference_diagnostics_point_to_exact_condition_fields(field, value, code, suffix):
    row = mapping()
    row[field] = value
    with pytest.raises(PreparationError) as caught:
        checked([mapping(), row])
    d = caught.value.diagnostic
    assert d["code"] == code
    assert d["issues"][0]["path"] == ["condition_coverage", 1, *suffix]
    assert "private.absent" not in dumps(d).decode() and "PRIVATE" not in dumps(d).decode()


def test_uncovered_interface_uses_plan_indexes_not_provider_identifiers():
    with pytest.raises(PreparationError) as caught:
        checked([])
    assert caught.value.diagnostic["issues"] == [
        {
            "path": ["condition_coverage"],
            "code": "missing_interface_coverage",
            "interface_path": ["plan", "children", 0, "interfaces", 0],
        }
    ]


def test_exhausted_case_work_remains_resource_exhaustion():
    p = plan(["turn"])
    p["children"][0]["interfaces"] = {
        "policy.result": {"kind": "function", "params": {"selected": BOOL}, "returns": BOOL}
    }
    view = Headers(Model.empty(), p["children"][0]["interfaces"], Budget())
    with pytest.raises(ResourceLimit):
        check(
            [mapping()],
            p,
            [{"id": "turn", "text": "Preserve unselected items."}],
            view,
            Model.empty(),
            Budget(3, 5),
        )


@pytest.mark.parametrize("structural", [True, False])
def test_preparation_compute_returns_located_schema_and_value_failures(structural):
    reply, inputs = prepared()
    reply["condition_coverage"][0]["cases"][1]["result_json"] = {"PRIVATE": 0} if structural else '"PRIVATE"'
    result = compute(request(reply, inputs), Budget())
    d = result["failure"]
    assert d["stage"] == "condition_coverage" and "plan" not in result
    assert d["issues"][0]["path"] == ["condition_coverage", 0, "cases", 1, "result_json"]
    assert d["code"] == ("invalid_fields" if structural else "case_type_mismatch")
    assert "PRIVATE" not in dumps(d).decode()
