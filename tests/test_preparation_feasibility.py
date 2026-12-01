"""General input-domain preflight and model-relative boundary preservation."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Model
from awm_adm.interaction.knowledge import search
from awm_adm.runtime.protocol import dumps
from awm_adm.teaching.compute import Headers, compute
from awm_adm.teaching.diagnostics import PreparationError
from awm_adm.teaching.feasibility import GUIDANCE, MAX_COUNT, PROFILE, check, contract
from awm_adm.teaching.prompt import specification
from awm_adm.teaching.provider_format import response_schema

from .interaction_support import plan, reply
from .ported.provider_fixtures import wire_expression
from .teaching_wire import native_reply
from .test_application import app_runtime as app_runtime
from .test_direct_ask import recorded
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_service import rig as rig
from .test_teaching_format import task as compute_task

BOOL = {"kind": "bool"}


def finite(size):
    return {"kind": "int", "min": 0, "max": size - 1}


def function(*sizes):
    return {"kind": "function", "params": {f"p{i}": finite(n) for i, n in enumerate(sizes)}, "returns": BOOL}


def planned(headers):
    p = plan(["turn-one"])
    p["children"][0]["interfaces"] = headers
    p["vocabulary"] = {"aliases": {}}
    return p


def preflight(p, work=100_000_000):
    budget = Budget(work, 5)
    proposed = {s: h for c in p["children"] for s, h in c["interfaces"].items()}
    return check(p, Headers(Model.empty(), proposed, budget), budget)


def test_connected_type_counts_and_input_products_are_exact_without_enumeration():
    headers = {
        "sample.Pair": {"kind": "type", "type": {"kind": "record", "fields": {"a": BOOL, "b": BOOL}}},
        "sample.unit": function(),
        "sample.select": {
            "kind": "function",
            "params": {
                "items": {"kind": "vector", "element": {"ref": "sample.Pair"}, "length": 2},
                "choice": {
                    "kind": "sum",
                    "variants": {"empty": {"kind": "record", "fields": {}}, "flag": BOOL},
                },
            },
            "returns": BOOL,
        },
        "sample.goal": {"kind": "goal", "state": finite(7)},
        "sample.transition": {"kind": "transition", "state": finite(5), "parameters": finite(3)},
        "sample.assertion": {
            "kind": "assertion",
            "params": {"flags": {"kind": "vector", "element": BOOL, "length": 0}},
        },
    }
    result = preflight(planned(headers))
    assert result["input_assignments_lower_bound"] == 1 + 48 + 7 + 15 + 1
    assert result["interface_count"] == 5 and result["count_exact"]
    assert result["authority"] == "local_structural_check"
    assert result["semantic_scope_verified"] is False and result["full_validation_required"]


@pytest.mark.parametrize("kind", ["function", "assertion", "transition"])
def test_large_cartesian_products_fail_before_body_construction(kind):
    header = function(65536, 65536)
    if kind == "assertion":
        header = {"kind": kind, "params": header["params"]}
    if kind == "transition":
        header = {"kind": kind, "state": finite(65536), "parameters": finite(65536)}
    with pytest.raises(PreparationError) as caught:
        preflight(planned({"private.DO_NOT_ECHO": header}))
    d = caught.value.diagnostic
    assert d["code"] == "representation_capacity_exceeded"
    assert d["checked_capacity"]["input_assignments_lower_bound"] == 2**32
    assert d["checked_capacity"]["count_exact"]
    assert d["provider_report"] is None and d["checked_error"] is None
    assert d["automatic_replanning"] is False and d["learning_started"] is False
    assert "DO_NOT_ECHO" not in dumps(d).decode()


def test_sum_across_atomic_children_is_checked_against_the_shared_budget():
    p = planned({"sample.one": function(1001, 50000)})
    p["children"].append({**deepcopy(p["children"][0]), "interfaces": {"sample.two": function(1001, 50000)}})
    with pytest.raises(PreparationError) as caught:
        preflight(p)
    d = caught.value.diagnostic["checked_capacity"]
    assert d["input_assignments_lower_bound"] == 100_100_000
    assert d["interface_count"] == 2
    assert all(
        i["input_assignments_lower_bound"] < d["available_validation_work"] for i in d["largest_interfaces"]
    )


def test_counting_saturates_safely_and_diagnostics_remain_bounded():
    p = planned({f"sample.f{i}": function(*([65536] * 32)) for i in range(10)})
    with pytest.raises(PreparationError) as caught:
        preflight(p)
    d = caught.value.diagnostic
    assert d["checked_capacity"]["input_assignments_lower_bound"] == MAX_COUNT
    assert d["checked_capacity"]["count_exact"] is False
    assert len(d["checked_capacity"]["largest_interfaces"]) == 8
    assert d["checked_capacity"]["interfaces_complete"] is False
    assert len(dumps(d)) < 6000


def test_actual_remaining_work_not_catalog_capacity_controls_the_preflight():
    p = planned({"sample.one": function(20, 20)})
    assert preflight(p, work=3000)["status"] == "lower_bound_within_budget"
    budget = Budget(3000, 5)
    view = Headers(Model.empty(), p["children"][0]["interfaces"], budget)
    budget.tick(2650)
    with pytest.raises(PreparationError) as caught:
        check(p, view, budget)
    assert caught.value.diagnostic["checked_capacity"]["available_validation_work"] < 400


def test_new_tasks_check_capacity_without_reinterpreting_historical_preparations():
    p = planned({"sample.one": function(65536, 65536)})
    wire = native_reply({"status": "ready", "message": "Ready", "plan_json": dumps(p).decode()})
    original = compute_task(wire)
    old = compute(original, Budget())
    assert "plan" in old and "representation_assessment" not in old
    fresh = compute({**original, "representation_profile": PROFILE}, Budget())
    assert fresh["failure"]["authority"] == "local_structural_check" and "plan" not in fresh
    # This profile does not enable refinement synthesis or relax type validation.
    with pytest.raises(ValueError, match="plain finite carriers"):
        Headers(
            Model.empty(),
            {
                "sample.bad": {
                    "kind": "function",
                    "params": {
                        "x": {"kind": "refined", "base": BOOL, "where": {"op": "literal", "value": True}}
                    },
                    "returns": BOOL,
                }
            },
            Budget(),
        )


@pytest.mark.parametrize("selected", [False, True])
def test_guidance_discloses_unchanged_bound_and_keeps_schema_and_observations(selected):
    source = {
        "objective": "Retain scoped behavior",
        "inputs": [
            {
                "id": "turn",
                "text": "Exact observation",
                "knowledge_intent": {"role": "observation", "basis": "Source at immutable identity"},
            }
        ],
        "representation_profile": PROFILE,
        "local_maintenance": {"max_work": 123456},
    }
    if selected:
        source["material_manifest"] = {"entries": []}
    spec = specification(source, {}, {}, None)
    assert GUIDANCE in spec["instructions"]
    assert spec["context"]["inputs"] == source["inputs"]
    assert spec["context"]["representation_contract"] == contract(source)
    assert contract(source)["validation_work_ceiling"] == 123456
    assert spec["schema"] == response_schema(
        temporal_evidence=selected, assessed=True, reaffirmation=True, coverage=True, measured=True
    )
    assert "not an observed application" in spec["instructions"]
    assert "Merely moving an expression into helpers" in spec["instructions"]
    assert all(s not in GUIDANCE.lower() for s in ("a-team", "nvidia", "pendingselection", "gpt-", "claude"))


def test_oversized_ready_proposal_stops_durably_without_learning_or_publication(rig):
    rt, gw = rig
    key = rt.create("Input-domain capacity check")["id"]
    recorded(rt, gw, {})
    before = rt.store.info(key)

    item = rt.interactions.submit(
        key,
        "teach",
        {
            "text": "Retain the observed bounded behavior",
            "knowledge_intent": {"role": "observation", "basis": "Synthetic historical inspection"},
        },
    )
    retained = task(rt, key, item["id"])
    # Historical work keeps its captured stop policy, without automatic replanning.
    retained.pop("task_cases_profile", None)
    with rt.store.db(key) as db:
        rt.conversations.teaching.save(db, retained)
    turn = retained["inputs"][0]["id"]
    assert rt.conversations.teaching.tick()
    from .interaction_support import respond

    p = planned({"sample.one": function(65536, 65536)})
    p["children"][0]["input_ids"] = [turn]
    respond(rt, {"status": "ready", "message": "Ready", "plan_json": dumps(p).decode()})
    outcome = rt.interactions.get(key, item["id"])
    stopped = task(rt, key, item["id"])
    assert outcome["failure_code"] == "representation_capacity_exceeded"
    assert outcome["failure_diagnostics"] == stopped["failure_diagnostics"]
    assert stopped["specification"] is None and stopped["execution_authorized"] is False
    assert stopped["inputs"] == retained["inputs"]
    assert rt.store.info(key) == before and rt.learning.usage()["calls"] == 1
    with rt.store.db(key) as db:
        for table in ("episodes", "learning_receipts", "chat_questions"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert not rt.conversations.tick() and rt.learning.claim() is None


def test_guarded_model_scope_preserves_observation_and_checks_all_inputs(rig):
    rt, gw = rig
    identity = {"kind": "enum", "values": ["first", "second"]}
    output = {"kind": "enum", "values": ["allowed", "not_allowed", "outside_scope"]}
    intent = {
        "role": "observation",
        "basis": "Synthetic observed decision with distinct identities; not an adopted requirement",
    }
    text = "Retain the observed decision for distinct identities. A duplicate is outside this abstraction, not an application error."

    def scoped(p):
        p["children"][0]["interfaces"] = {
            "sample.decision": {
                "kind": "function",
                "params": {"left": identity, "right": identity, "ready": BOOL},
                "returns": output,
            }
        }
        p["vocabulary"] = {"aliases": {}}

    key, uid = preparation(rt, gw, mutate=scoped, text=text, knowledge_intent=intent)
    assessment = task(rt, key, uid)["specification"]["representation_assessment"]
    assert assessment["input_assignments_lower_bound"] == 8 and assessment["semantic_scope_verified"] is False
    pump(rt, key, uid, lambda _: has_ready(rt))

    def literal(value):
        return {"op": "literal", "value": value, "type": output}

    expr = {
        "op": "if",
        "condition": {"op": "eq", "args": [{"op": "var", "name": "left"}, {"op": "var", "name": "right"}]},
        "then": literal("outside_scope"),
        "else": {
            "op": "if",
            "condition": {"op": "var", "name": "ready"},
            "then": literal("allowed"),
            "else": literal("not_allowed"),
        },
    }
    reply(
        rt,
        {
            "format": "adm-construction/1",
            "result": {
                "status": "draft",
                "definitions": {"sample.decision": {"body": wire_expression(expr)}},
                "declarations": [],
                "discard": [],
                "retractions": [],
                "summary": "Source-scoped observation with an explicit model boundary",
            },
        },
    )
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert done["execution"]["steps"][0]["status"] == "accepted"
    rows = search(rt, key, kind="declaration")["items"]
    evidence = next(e["teaching_intent"] for e in rows[0]["evidence"] if "teaching_intent" in e)
    assert evidence["inputs"][0]["knowledge_intent"] == intent and evidence["inputs"][0]["text"] == text
    for left in identity["values"]:
        for right in identity["values"]:
            for ready in (False, True):
                result = rt.query(
                    key,
                    {
                        "op": "evaluate",
                        "module": "sample",
                        "expression": {
                            "op": "call",
                            "function": "sample.decision",
                            "args": {
                                "left": {"op": "literal", "value": left, "type": identity},
                                "right": {"op": "literal", "value": right, "type": identity},
                                "ready": {"op": "literal", "value": ready},
                            },
                        },
                    },
                )
                assert result["result"]["value"] == (
                    "outside_scope" if left == right else "allowed" if ready else "not_allowed"
                )
