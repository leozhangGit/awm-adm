"""Provenance is independent of finite representation. Recorded providers only.

These checks verify routing, typed execution and exact retained provenance, not
LLM interpretation reliability or correspondence to an external implementation.
"""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from awm_adm.interaction.knowledge import search
from awm_adm.knowledge_guidance import REPRESENTATION
from awm_adm.runtime.protocol import loads
from awm_adm.teaching.diagnostics import diagnostic
from awm_adm.teaching.models import ReaffirmingTemporalPlan
from awm_adm.teaching.prompt import ASSESSED_PROMPT_FORMATS, specification

from .interaction_support import reply, respond
from .ported.provider_fixtures import wire_expression
from .test_application import app_runtime as app_runtime
from .test_direct_ask import recorded, work
from .test_direct_teach import has_ready, preparation, pump
from .test_learning_service import rig as rig
from .test_preparation_readiness import gap, unsupported

BOOL = {"kind": "bool"}


def behavior(plan):
    plan["summary"] = "Finite behavior in the linked source scope"
    plan["children"][0].update(
        objective="Retain the linked scope and provenance of the predicate and one-step workflow",
        interfaces={
            "inspection.permits": {
                "kind": "function",
                "params": {"ready": BOOL, "closed": BOOL},
                "returns": BOOL,
            },
            "inspection.apply": {
                "kind": "transition",
                "state": BOOL,
                "parameters": {"kind": "record", "fields": {}},
            },
            "inspection.done": {"kind": "goal", "state": BOOL},
        },
    )
    plan["vocabulary"] = {"aliases": {}}


def definitions():
    return {
        "format": "adm-construction/1",
        "result": {
            "status": "draft",
            "definitions": {
                "inspection.permits": {
                    "body": wire_expression(
                        {
                            "op": "and",
                            "args": [
                                {"op": "var", "name": "ready"},
                                {"op": "not", "args": [{"op": "var", "name": "closed"}]},
                            ],
                        }
                    )
                },
                "inspection.apply": {
                    "legal": wire_expression({"op": "not", "args": [{"op": "var", "name": "state"}]}),
                    "next": wire_expression({"op": "literal", "value": True}),
                    "cost": wire_expression({"op": "literal", "value": 1}),
                },
                "inspection.done": {"body": wire_expression({"op": "var", "name": "state"})},
            },
            "declarations": [],
            "discard": [],
            "retractions": [],
            "summary": "Authored synthetic behavior fixture",
        },
    }


@pytest.mark.parametrize("role", ["observation", "adopted_rule"])
def test_behavior_retains_caller_role_through_acquisition_execution_and_snapshot(rig, role):
    rt, gateway = rig
    basis = (
        "Synthetic inspection at immutable revision " + "a" * 40 + "; no deployed execution observed."
        if role == "observation"
        else "Caller adopted this finite behavior as a design requirement."
    )
    intent = {"role": role, "basis": basis}
    text = (
        "Retain the following behavior in the supplied scope. The Boolean predicate is true "
        "exactly when ready and not closed. The workflow state is Boolean: false means "
        "unapplied and true means applied. Its sole operation is legal only while false "
        "and sets the state to true, with cost one; the goal is true. "
    ) + basis
    key, uid = preparation(rt, gateway, mutate=behavior, text=text, knowledge_intent=intent)
    pump(rt, key, uid, lambda _: has_ready(rt))
    task = rt.conversations.teaching.get(key, uid)
    assert task["specification"]["children"][0]["material"] is None
    inputs = task["execution"]["steps"][0]["episode_input"]["task"]["owner_inputs"]
    assert inputs[0]["knowledge_intent"] == intent and inputs[0]["text"] == text
    reply(rt, definitions())
    pump(rt, key, uid, lambda t: t["execution"]["steps"][0]["status"] == "accepted")
    rows = search(rt, key, kind="declaration")["items"]
    assert {row["name"] for row in rows} == {"inspection.permits", "inspection.apply", "inspection.done"}
    for row in rows:
        evidence = [e["teaching_intent"] for e in row["evidence"] if "teaching_intent" in e]
        assert len(evidence) == 1
        assert evidence[0]["inputs"][0]["knowledge_intent"] == intent
        assert evidence[0]["inputs"][0]["text"] == text
        assert evidence[0]["prepared_kind"] == "capability"
        assert evidence[0]["external_truth"] == "not_established"
        assert evidence[0]["human_review"] == "not_established"
    assert rt.store.info(key)["mode"] == "backward"
    assert not rt.sources.versions(key)
    assert rt.conversations.context(key)["source_policy_generation"] == 0
    for ready, closed in [(False, False), (False, True), (True, False), (True, True)]:
        result = rt.query(
            key,
            {
                "op": "evaluate",
                "module": "inspection",
                "expression": {
                    "op": "call",
                    "function": "inspection.permits",
                    "args": {
                        "ready": {"op": "literal", "value": ready},
                        "closed": {"op": "literal", "value": closed},
                    },
                },
            },
        )
        assert result["result"]["status"] == "succeeded"
        assert result["result"]["value"] is (ready and not closed)
    result = rt.query(
        key,
        {
            "op": "find_plan",
            "module": "inspection",
            "initial_state": False,
            "goal": "inspection.done",
            "transitions": ["inspection.apply"],
        },
    )
    assert result["result"]["status"] == "succeeded"
    assert result["result"]["steps"] == 1
    copy = rt.create("Independent provenance copy", snapshot=deepcopy(rt.store.snapshot(key)))["id"]
    copied = search(rt, copy, kind="declaration")["items"]
    assert {r["name"]: (r["definition"], r["evidence"]) for r in copied} == {
        r["name"]: (r["definition"], r["evidence"]) for r in rows
    }


@pytest.mark.parametrize("selected", [False, True])
def test_preparation_explains_representation_without_reclassifying_inputs(selected):
    intent = {"role": "observation", "basis": "Attributed bounded inspection"}
    task = {
        "objective": "Retain the described behavior",
        "inputs": [{"id": "i", "text": "Original", "knowledge_intent": intent}],
    }
    if selected:
        task["material_manifest"] = {"entries": []}
    spec = specification(task, {}, {}, None)
    assert spec["context"]["inputs"] == task["inputs"]
    assert REPRESENTATION in spec["instructions"]
    assert (
        REPRESENTATION
        in spec["schema"]["properties"]["plan"]["anyOf"][0]["properties"]["kind"]["description"]
    )
    assert spec["prompt_version"] == f"adm-teaching-preparation/{42 if selected else 43}"
    for term in ("a-team", "nvidia", "voyager", "gpt-", "claude"):
        assert term not in spec["instructions"].lower()
    another = specification({**task, "provider_model": "another-model"}, {}, {}, None)
    another["context"]["temporal_context"] = spec["context"]["temporal_context"]
    assert spec == another


def test_facts_still_reject_executable_interfaces_with_precise_diagnostic():
    value = {
        "kind": "facts",
        "summary": "Invalid representation",
        "children": [
            {
                "kind": "facts",
                "objective": "A conditional observation",
                "input_ids": ["original"],
                "interfaces": {"sample.fn": {"kind": "function"}},
            }
        ],
    }
    with pytest.raises(ValidationError) as error:
        ReaffirmingTemporalPlan.model_validate(value)
    issue = diagnostic("plan", "invalid_fields", error.value)["issues"][0]
    assert issue["rule"] == "facts_mapping_required"
    assert "observation provenance" in issue["hint"]


@pytest.mark.parametrize("limited", [False, True])
def test_observation_gaps_and_genuine_limits_do_not_publish_or_retry(rig, limited):
    rt, gateway = rig
    key = rt.create("Unresolved behavior")["id"]
    recorded(rt, gateway, {})
    before = rt.store.info(key)
    body = {
        "text": "Model the supplied behavior",
        "idempotency_key": "one-intent",
        "knowledge_intent": {"role": "observation", "basis": "Supplied inspection"},
    }
    item = rt.interactions.submit(key, "teach", body)
    assert rt.conversations.teaching.tick()
    turn = work(rt, key, item["id"])["turn_id"]
    value = (
        unsupported(turn)
        if limited
        else gap(turn, kind="representation_bounds", question="Which finite abstraction should this cover?")
    )
    respond(rt, value)
    result = rt.interactions.get(key, item["id"])
    assert result["status"] == ("unsupported" if limited else "needs_input")
    assert result["preparation_assessment"]["classification_authority"] == "provider_proposed"
    assert rt.store.info(key) == before
    assert rt.interactions.submit(key, "teach", body)["id"] == item["id"]
    assert rt.learning.usage()["calls"] == 1
    assert not rt.conversations.teaching.tick() and rt.learning.claim() is None
    with rt.store.db(key) as db:
        assert db.execute("SELECT count(*) FROM episodes").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM learning_receipts").fetchone()[0] == 0


@pytest.mark.parametrize(
    "previous",
    [
        "adm-teaching-preparation/22",
        "adm-teaching-preparation/23",
        "adm-teaching-preparation/26",
        "adm-teaching-preparation/27",
    ],
)
def test_dispatched_preparation_keeps_its_decoder_and_identity(rig, monkeypatch, previous):
    from awm_adm.runtime.protocol import dumps
    from awm_adm.teaching.prompt import specification as current

    from .interaction_support import plan

    def old_spec(*args):
        result = current(*args)
        result["prompt_version"] = previous
        return result

    rt, gateway = rig
    key = rt.create("Retained work")["id"]
    recorded(rt, gateway, {})
    with monkeypatch.context() as patch:
        patch.setattr("awm_adm.teaching.service.specification", old_spec)
        item = rt.interactions.submit(key, "teach", {"text": "A bounded function", "idempotency_key": "old"})
        assert rt.conversations.teaching.tick()
    assert (
        ASSESSED_PROMPT_FORMATS[previous]
        == f"awm-adm-teaching-reply/{8 if previous.endswith(('/22', '/26')) else 9}"
    )
    respond(
        rt,
        {
            "status": "ready",
            "message": "Prepared",
            "plan_json": dumps(plan([work(rt, key, item["id"])["turn_id"]])).decode(),
        },
    )
    retained = rt.conversations.teaching.get(key, item["id"])
    assert retained["status"] == "queued"
    with rt.store.db() as db:
        grants = [loads(row[0]) for row in db.execute("SELECT body FROM grants")]
    matching = [g for g in grants if g.get("conversation_work_id") == item["id"]]
    assert len(matching) == 1 and matching[0]["provenance"]["prompt_version"] == previous
