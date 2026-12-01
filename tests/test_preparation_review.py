"""Receiver measurements and condition-specific contrasts, using synthetic data."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Model
from awm_adm.engine.errors import InvalidIR
from awm_adm.learning.repair_components import check as check_components
from awm_adm.runtime.protocol import dumps
from awm_adm.teaching.compute import Headers, compute
from awm_adm.teaching.coverage import check
from awm_adm.teaching.diagnostics import PreparationError
from awm_adm.teaching.preparation_review import check_contrasts, measure
from awm_adm.teaching.provider_format import MEASURED_LEGACY_PROFILE

from .interaction_support import plan
from .teaching_wire import native_reply
from .test_application import app_runtime as app_runtime
from .test_direct_ask import recorded, work
from .test_learning_service import rig as rig
from .test_service_settings import change
from .test_teaching_format import task

BOOL = {"kind": "bool"}


def test_too_small_preparation_reservation_stops_before_dispatch_without_enlarging_it(rig):
    rt, gw = rig
    recorded(rt, gw, {})
    call = rt.settings.get()["values"]["llm_call"] | {"max_input_tokens": 64000}
    change(rt, llm_call=call)
    key = rt.create("Small preparation reservation")["id"]
    item = rt.interactions.submit(key, "teach", {"text": "Teach a finite Boolean decision."})
    assert rt.conversations.teaching.tick()
    current = work(rt, key, item["id"])
    assert current["status"] == "failed", current
    assert current["failure_code"] == "invalid_limits", current
    assert rt.learning.claim() is None
    assert rt.settings.get()["values"]["llm_call"]["max_input_tokens"] == 64000
    with rt.store.db() as db:
        assert db.execute("SELECT count(*) FROM grants").fetchone()[0] == 0


def header(*sizes):
    return {
        "kind": "function",
        "params": {f"p{i}": {"kind": "int", "min": 0, "max": n - 1} for i, n in enumerate(sizes)},
        "returns": BOOL,
    }


def resource_reply(candidate, *, reported="Provider estimates that this exceeds the limit"):
    return {
        "profile": MEASURED_LEGACY_PROFILE,
        "message": reported,
        "missing_information": [],
        "unsupported_capabilities": [
            {
                "kind": "resource_limit",
                "input_ids": ["turn"],
                "requested_capability": "A finite decision",
                "limitation": reported,
            }
        ],
        "question": None,
        "plan": None,
        "condition_coverage": [],
        "capacity_candidate": candidate,
    }


def candidate(*sizes):
    p = plan(["turn"])
    p["children"][0]["interfaces"] = {"sample.decision": header(*sizes)}
    raw = native_reply({"status": "ready", "message": "Scope", "plan_json": dumps(p).decode()})["plan"]
    return {"types": raw["types"], "interfaces": raw["children"][0]["interfaces"]}


def assess(reply):
    t = task(dumps(reply).decode(), input_ids=["turn"])
    t["reply_format"] = MEASURED_LEGACY_PROFILE
    return compute(t, Budget(100_000_000, 10))


def test_receiver_recomputes_products_without_trusting_provider_arithmetic():
    reply = resource_reply(
        candidate(3, 48, 18, 3, 5, 7, 3, 3), reported="195955200 argument checks exceed 100000000"
    )
    result = assess(reply)
    assert "plan" not in result and "contracts" not in result
    assessment = result["reply"]["assessment"]
    assert assessment["kind"] == "representation_unresolved"
    capacity = assessment["capacity_assessment"]
    assert capacity["status"] == "capacity_exceeded_not_established"
    assert capacity["checked_capacity"]["input_assignments_lower_bound"] == 2_449_440
    assert capacity["checked_capacity"]["validation_work_lower_bound"] == 24_494_400
    assert capacity["semantic_scope_verified"] is False
    assert capacity["full_validation_required"] and not capacity["automatic_retry"]


@pytest.mark.parametrize(
    "sizes,status", [(None, "unmeasured_representation"), ((65536, 65536), "candidate_lower_bound_exceeded")]
)
def test_missing_or_excessive_candidate_is_unresolved_without_publication(sizes, status):
    result = assess(resource_reply(candidate(*sizes) if sizes else None))
    assert "plan" not in result and "contracts" not in result
    capacity = result["reply"]["assessment"]["capacity_assessment"]
    assert capacity["status"] == status
    assert capacity["authority"] == ("local_structural_check" if sizes else "provider_report_not_verified")


def test_capacity_probe_cannot_smuggle_a_ready_plan_or_malformed_headers():
    reply = resource_reply(candidate(2))
    reply["capacity_candidate"]["interfaces"][0]["params"][0]["type_id"] = "missing"
    assert assess(reply)["failure"]["code"] == "missing_or_cyclic_type"
    reply = resource_reply(candidate(2))
    reply["unsupported_capabilities"] = []
    reply["missing_information"] = [
        {"kind": "meaning", "input_ids": ["turn"], "subject": "Choice", "detail": "Which?"}
    ]
    reply["question"] = "Which?"
    assert assess(reply)["failure"]["code"] == "unexpected_capacity_candidate"


def row(path, cases):
    return {
        "symbol": "sample.decision",
        "input_id": "turn",
        "material_id": None,
        "source_quote": "Preserve both exceptions.",
        "condition": "A distinct exception",
        "mapping": "input",
        "input_paths": ["trigger", "eligible"],
        "dependencies": [],
        "result_meaning": "A proposed conditional result",
        "cases": cases,
        "contrast": {"input_paths": [path], "case_indices": [0, 1]},
    }


def case(trigger, eligible, result):
    return {
        "inputs_json": dumps({"trigger": trigger, "eligible": eligible}).decode(),
        "result_json": dumps(result).decode(),
    }


def check_rows(rows):
    p = plan(["turn"])
    p["children"][0]["interfaces"] = {
        "sample.decision": {
            "kind": "function",
            "params": {"trigger": BOOL, "eligible": BOOL},
            "returns": BOOL,
        }
    }
    b = Budget()
    view = Headers(Model.empty(), p["children"][0]["interfaces"], b)
    # Existing literal/type/collision validation remains authoritative and unchanged.
    checked = check(rows, p, [{"id": "turn", "text": "Preserve both exceptions."}], view, Model.empty(), b)
    check_contrasts(rows, p, b)
    return checked


def test_independent_conditions_can_share_quote_but_need_own_isolated_cases():
    a = row("trigger", [case(False, True, False), case(True, True, True)])
    b = row("eligible", [case(True, False, False), case(True, True, True)])
    result = check_rows([a, b])
    assert result["semantic_scope_verified"] is False
    wrong = deepcopy(b)
    wrong["cases"] = a["cases"]
    with pytest.raises(PreparationError) as error:
        check_rows([a, wrong])
    assert error.value.diagnostic["code"] == "unchanged_contrast_path"
    assert error.value.diagnostic["issues"][0]["path"] == ["condition_coverage", 1, "contrast"]


@pytest.mark.parametrize(
    "defect,code",
    [
        ("confounded", "unrelated_contrast_variation"),
        ("same_result", "unchanged_contrast_result"),
        ("missing", "missing_condition_contrast"),
    ],
)
def test_contrasts_reject_confounded_and_vacuous_examples(defect, code):
    value = row("eligible", [case(True, False, False), case(True, True, True)])
    if defect == "confounded":
        value["cases"][0] = case(False, False, False)
    if defect == "same_result":
        value["cases"][0] = case(True, False, True)
    if defect == "missing":
        value["contrast"] = None
    with pytest.raises(PreparationError) as error:
        check_rows([value])
    assert error.value.diagnostic["code"] == code


def test_branch_specific_inputs_reduce_products_without_omitting_variant_cases():
    broad = measure({"sample.f": header(40, 40, 3)}, Model.empty(), Budget())
    narrow = {
        "kind": "function",
        "params": {
            "request": {
                "kind": "sum",
                "variants": {
                    "first": {
                        "kind": "record",
                        "fields": {
                            "item": {"kind": "int", "min": 0, "max": 39},
                            "eligible": {"kind": "int", "min": 0, "max": 2},
                        },
                    },
                    "second": {"kind": "int", "min": 0, "max": 39},
                },
            }
        },
        "returns": BOOL,
    }
    checked = measure({"sample.f": narrow}, Model.empty(), Budget())
    assert broad["input_assignments_lower_bound"] == 4800
    assert checked["input_assignments_lower_bound"] == 160
    assert checked["semantic_scope_verified"] is False  # The intended domain must justify the variants.


def test_repair_components_must_be_reachable_from_original_operations():
    scope = {"roots": ["sample.root"], "added": ["sample.part"]}
    declarations = {
        "sample.root": {"kind": "function", "body": {"op": "call", "function": "sample.part", "args": {}}},
        "sample.part": {"kind": "function", "body": {"op": "literal", "value": True}},
    }
    check_components(scope, declarations, Budget())
    declarations["sample.root"]["body"] = {"op": "literal", "value": True}
    with pytest.raises(InvalidIR, match="support an original"):
        check_components(scope, declarations, Budget())
