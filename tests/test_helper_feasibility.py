"""Private helper feedback preserves contracts, evidence and full admission."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Model
from awm_adm.learning.helper_feasibility import HelperCapacityExceeded, check
from awm_adm.teaching.construction_policy import PROFILE

from .interaction_support import reply
from .ported.provider_fixtures import wire_declaration
from .test_application import app_runtime as app_runtime
from .test_construction_scope import BOOL, behavior, composed
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_attempt_policy import ready_wire
from .test_learning_service import rig as rig


def function(params):
    return {"kind": "function", "params": params, "returns": BOOL, "body": {"op": "literal", "value": True}}


def inspect(headers, budget=None, *, direct=False):
    required = function({"value": BOOL})
    contract = {"required_symbols": ["rules.main"], "interfaces": {"rules.main": required}}
    return check(
        {"task": {} if direct else {"construction_profile": PROFILE}},
        Model.empty(),
        contract,
        headers,
        budget if budget is not None else Budget(),
    )


def test_huge_helper_is_reported_without_enumeration_or_retention():
    state = {"kind": "enum", "values": [f"s{i}" for i in range(16)]}
    helper = function({"state": state, "states": {"kind": "vector", "element": state, "length": 8}})
    budget = Budget(max_work=100_000_000)
    with pytest.raises(HelperCapacityExceeded) as error:
        inspect({"helpers.member": helper}, budget)
    diagnostic = error.value.as_dict()
    capacity = diagnostic["context"]["checked_capacity"]
    large = capacity["largest_interfaces"][0]
    assert large["symbol"] == "helpers.member" and large["role"] == "helper"
    assert large["input_assignments_lower_bound"] == 68_719_476_736
    assert capacity["validation_work_lower_bound"] > budget.max_work
    assert capacity["semantic_scope_verified"] is False
    assert diagnostic["context"]["draft_update_retained"] is False
    assert budget.used < 1000


def test_helper_costs_are_summed_with_required_interfaces_and_saturated():
    small = function({"value": {"kind": "int", "min": 0, "max": 99}})
    with pytest.raises(HelperCapacityExceeded) as error:
        inspect({"helpers.a": small, "helpers.b": small}, Budget(max_work=500))
    assert error.value.context["checked_capacity"]["interface_count"] == 3
    huge = function({"value": {"kind": "int", "min": 0, "max": 10**30}})
    with pytest.raises(HelperCapacityExceeded) as error:
        inspect({"helpers.huge": huge})
    assert error.value.context["checked_capacity"]["count_exact"] is False


def test_named_plain_types_are_counted_and_unknown_or_refined_types_not_guessed():
    typed = {"kind": "type", "type": BOOL}
    result = inspect({"types.flag": typed, "helpers.a": function({"value": {"ref": "types.flag"}})})
    assert result["coverage_complete"] is True
    for spec in [
        {"ref": "types.missing"},
        {"kind": "refined", "base": BOOL, "where": {"op": "literal", "value": True}},
    ]:
        result = inspect({"helpers.a": function({"value": spec})})
        assert result["coverage_complete"] is False
        assert result["uncounted_symbols"] == ["helpers.a"]
        assert result["full_validation_required"] is True
    assert inspect({"helpers.a": function({"value": BOOL})}, direct=True) is None


def test_excessive_helper_update_is_repaired_under_same_contract_and_provenance(rig):
    rt, gw = rig
    intent = {"role": "observation", "basis": "Synthetic immutable inspection, not a new design requirement"}
    key, uid = preparation(rt, gw, mutate=behavior, knowledge_intent=intent)
    before = rt.store.info(key)["revision_id"]
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    contract = deepcopy(context["task"]["acquisition_contract"])
    names = contract["allowed_helpers"]
    reply(rt, composed(names))
    pump(rt, key, uid, lambda _: has_ready(rt))
    episode_id = task(rt, key, uid)["execution"]["steps"][0]["episode_id"]
    previous_draft = deepcopy(rt.learning.episode(key, episode_id)["draft"])
    excessive = composed(names, second=True)
    excessive["result"]["declarations"][0]["body"] = wire_declaration(
        function({"value": {"kind": "vector", "element": BOOL, "length": 32}})
    )
    reply(rt, excessive)
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    assert context["feedback"][0]["error"]["code"] == "helper_capacity_exceeded"
    assert context["task"]["acquisition_contract"] == contract
    assert context["task"]["owner_inputs"][0]["knowledge_intent"] == intent
    assert rt.store.info(key)["revision_id"] == before
    assert rt.learning.episode(key, episode_id)["draft"] == previous_draft
    corrected = composed(names, second=True)
    reply(rt, corrected)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "accepted" and ep["usage"]["calls"] == 3
    assert ep["body"]["task"]["acquisition_contract"] == contract
