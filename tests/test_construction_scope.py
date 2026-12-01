"""Composed observed behavior, bounded helper scope and honest stalled outcomes."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Model
from awm_adm.engine.data import encode
from awm_adm.engine.errors import ADMError
from awm_adm.interaction.knowledge import search
from awm_adm.providers.acquisition_format import decode
from awm_adm.teaching.construction_policy import PROFILE, check_helpers, helper_names
from awm_adm.teaching.prompt import specification

from .interaction_support import reply
from .ported.provider_fixtures import wire_declaration, wire_expression
from .test_application import app_runtime as app_runtime
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_attempt_policy import ready_wire
from .test_learning_service import rig as rig
from .test_service_settings import change
from .test_teaching_format import check, proposed

BOOL = {"kind": "bool"}


def behavior(plan):
    plan["children"][0].update(
        objective="Retain the observed decision in the supplied immutable scope",
        interfaces={
            "workflow.decision": {
                "kind": "function",
                "params": {"ready": BOOL, "blocked": BOOL},
                "returns": BOOL,
            }
        },
    )
    plan["vocabulary"] = {"aliases": {}}


def expression(name):
    return {"op": "var", "name": name}


def body(expr):
    return {"kind": "function", "params": {"value": BOOL}, "returns": BOOL, "body": expr}


def composed(names, second=False):
    expr = {
        "op": "and",
        "args": [
            {"op": "call", "function": names[0], "args": {"value": expression("ready")}},
            {"op": "call", "function": names[1], "args": {"value": expression("blocked")}},
        ],
    }
    index = 1 if second else 0
    helper = body({"op": "not", "args": [expression("value")]} if second else expression("value"))
    return {
        "format": "adm-construction/1",
        "result": {
            "status": "draft",
            "definitions": {"workflow.decision": None if second else {"body": wire_expression(expr)}},
            "declarations": [{"symbol": names[index], "body": wire_declaration(helper)}],
            "discard": [],
            "retractions": [],
            "summary": "Synthetic connected behavior with unchanged observation meaning",
        },
    }


def test_composed_helpers_publish_atomically_with_exact_observation_provenance(rig):
    rt, gw = rig
    intent = {
        "role": "observation",
        "basis": "Synthetic inspected source at immutable revision abc; not an adopted requirement.",
    }
    text = "The inspected decision is true exactly when ready and not blocked; preserve this as a code observation."
    key, uid = preparation(rt, gw, mutate=behavior, text=text, knowledge_intent=intent)
    base = rt.store.info(key)["revision_id"]
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, wire, context = ready_wire(rt)
    contract = context["task"]["acquisition_contract"]
    names = contract["allowed_helpers"]
    assert len(names) == 31 and contract["max_declarations"] == 32
    assert (
        "not extra objectives or independent evidence"
        in specification(task(rt, key, uid), {}, None, None)["instructions"]
    )
    reply(rt, composed(names))
    pump(rt, key, uid, lambda _: has_ready(rt))
    assert rt.store.info(key)["revision_id"] == base
    _, _, context = ready_wire(rt)
    assert context["task"]["acquisition_contract"] == contract
    assert context["feedback"][0]["error"]["context"]["missing_dependencies"] == [names[1]]
    reply(rt, composed(names, second=True))
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "accepted" and ep["usage"]["calls"] == 2
    rows = search(rt, key, kind="declaration")["items"]
    assert {r["name"] for r in rows} == {"workflow.decision", *names[:2]}
    for row in rows:
        evidence = [e["teaching_intent"] for e in row["evidence"] if "teaching_intent" in e]
        assert evidence[0]["inputs"][0]["knowledge_intent"] == intent
        assert evidence[0]["inputs"][0]["text"] == text
        assert evidence[0]["external_truth"] == "not_established"
    for ready in (False, True):
        for blocked in (False, True):
            result = rt.query(
                key,
                {
                    "op": "evaluate",
                    "module": "workflow",
                    "expression": {
                        "op": "call",
                        "function": "workflow.decision",
                        "args": {
                            "ready": {"op": "literal", "value": ready},
                            "blocked": {"op": "literal", "value": blocked},
                        },
                    },
                },
            )
            assert result["result"]["value"] is (ready and not blocked)


def test_helper_allocation_is_frozen_bounded_and_legacy_scope_remains_closed():
    child = {"interfaces": {"sample.output": {"kind": "function", "params": {}, "returns": BOOL}}}
    task_input = {
        "context": {"revision_id": "pinned"},
        "input_ids": ["turn"],
        "construction_profile": PROFILE,
    }
    names = helper_names(task_input, child, 0, set(), 4)
    assert len(names) == 3 and helper_names(task_input, child, 0, set(), 4) == names
    assert helper_names(task_input, child, 1, set(), 4) != names
    assert helper_names(task_input, child, 0, set(), 1) == []
    assert helper_names({}, child, 0, set(), 4) == []
    assert check(proposed())["contracts"][0]["allowed_helpers"] == []
    with pytest.raises(ADMError):
        helper_names(task_input, child, 0, {names[0]}, 4)
    with pytest.raises(ADMError):
        check_helpers(
            {"task": {"construction_profile": PROFILE}},
            Model.empty(),
            {"required_symbols": []},
            {names[0]: {"kind": "assertion"}},
        )


@pytest.mark.parametrize("defect", ["outside_scope", "wrong_kind", "unused", "wrong_type"])
def test_helpers_cannot_escape_scope_or_local_validation(rig, defect):
    rt, gw = rig
    change(rt, learning_attempts=1)
    key, uid = preparation(rt, gw, mutate=behavior)
    base = rt.store.info(key)["revision_id"]
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    names = context["task"]["acquisition_contract"]["allowed_helpers"]
    value = composed(names)
    value["result"]["declarations"] += composed(names, second=True)["result"]["declarations"]
    helper = value["result"]["declarations"][0]
    if defect == "outside_scope":
        helper["symbol"] = "foreign.unrequested"
    elif defect == "wrong_kind":
        helper["body"] = wire_declaration({"kind": "type", "type": BOOL})
    elif defect == "unused":
        value["result"]["definitions"]["workflow.decision"]["body"] = wire_expression(
            {"op": "literal", "value": True}
        )
    else:
        helper["body"] = wire_declaration(body({"op": "literal", "value": 4}))
    reply(rt, value)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] != "accepted" and rt.store.info(key)["revision_id"] == base
    assert ep["history"][0]["status"] == ("complete" if defect == "wrong_type" else "invalid")
    if defect == "wrong_type":
        # Complete construction is not acceptance: ordinary admission type-checks it.
        assert ep["receipts"][0]["status"] == "rejected"


def test_unchanged_empty_drafts_stop_with_progress_scope_and_attributed_reason(rig):
    rt, gw = rig
    change(rt, learning_attempts=8)
    key, uid = preparation(rt, gw, mutate=behavior)
    base = rt.store.info(key)["revision_id"]
    for _ in range(3):
        pump(rt, key, uid, lambda _: has_ready(rt))
        reply(
            rt,
            {
                "format": "adm-construction/1",
                "result": {
                    "status": "draft",
                    "definitions": {"workflow.decision": None},
                    "declarations": [],
                    "discard": [],
                    "retractions": [],
                    "summary": "Cannot construct this representation reliably.",
                },
            },
        )
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    diag = ep["failure_diagnostics"]
    assert ep["reason"] == "no_progress" and ep["usage"]["calls"] == 3
    assert diag["missing_symbols"] == ["workflow.decision"]
    assert diag["helper_scope"]["permitted_count"] == 31
    assert diag["checked_error"]["code"] == "draft_incomplete"
    assert diag["provider_report"]["authority"] == "provider_report_not_verified"
    assert diag["automatic_replanning"] is False
    assert rt.interactions.get(key, uid)["failure_diagnostics"]["items"][0]["diagnostic"] == diag
    assert rt.store.info(key)["revision_id"] == base
    for _ in range(3):
        rt.learning.tick()
    assert rt.learning.episode(key, ep["id"])["usage"]["calls"] == 3


@pytest.mark.parametrize("construction", [True, False])
def test_replanning_stop_never_carries_executable_changes(construction):
    from awm_adm.engine.acquisition import DEFAULT_CONTRACT

    result = {"status": "needs_replanning", "summary": "Use connected components preserving meaning."}
    value = (
        {"format": "adm-construction/1", "result": result}
        if construction
        else {
            "format": "adm-finite-proposal/2",
            **result,
            "declarations": [],
            "retractions": [],
        }
    )
    assert (
        decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=construction)["status"]
        == "needs_replanning"
    )
    bad = deepcopy(value)
    (bad["result"] if construction else bad)["retractions"] = ["existing.rule"]
    with pytest.raises(ADMError):
        decode(encode(bad), Budget(), DEFAULT_CONTRACT, construction=construction)


@pytest.mark.parametrize("construction", [True, False])
def test_guidance_preserves_explicit_direct_contract_scope_and_wire_mode(construction):
    from awm_adm.engine.acquisition import DEFAULT_CONTRACT
    from awm_adm.providers.wire import specification as acquisition_specification

    context = {"task": {"acquisition_contract": deepcopy(DEFAULT_CONTRACT)}}
    spec = acquisition_specification(context, construction=construction)
    assert spec["context"] == context
    instructions = spec["instructions"]
    assert "null retains bounded exploration" in instructions
    assert "Other direct contracts retain" in instructions
    assert "In a complete-proposal response" in instructions
    assert "known executable slots use definitions" in instructions
    assert "For tasks marked awm-adm-teach-construction/1" in instructions
