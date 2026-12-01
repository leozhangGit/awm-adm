"""Condition-sensitive representations and attributed stops; recorded providers only."""

from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from awm_adm.engine import Budget
from awm_adm.engine.acquisition import DEFAULT_CONTRACT
from awm_adm.engine.data import encode
from awm_adm.engine.errors import ADMError
from awm_adm.learning.representation import provider_report
from awm_adm.providers.acquisition_format import decode, response_schema
from awm_adm.teaching.condition_guidance import INSTRUCTIONS
from awm_adm.teaching.prompt import ASSESSED_PROMPT_FORMATS, specification

from .interaction_support import reply
from .ported.provider_fixtures import wire_expression
from .test_application import app_runtime as app_runtime
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_attempt_policy import ready_wire
from .test_learning_service import rig as rig
from .test_teaching_revision import query, setup

BOOL = {"kind": "bool"}


def issue(symbol="policy.result", input_id="turn"):
    return {
        "affected_symbol": symbol,
        "input_id": input_id,
        "source_condition": "Preserve unselected items.",
        "missing_distinction": "The input omits whether this item is selected.",
        "suggested_change": "Represent selection explicitly or retain the conditional obligation.",
    }


def stopped(construction, detail=True):
    value = {"status": "needs_replanning", "summary": "A condition is absent from the interface."}
    if detail:
        value["representation_issue"] = issue()
    return (
        {"format": "adm-construction/1", "result": value}
        if construction
        else {"format": "adm-finite-proposal/2", **value, "declarations": [], "retractions": []}
    )


@pytest.mark.parametrize("construction", [True, False])
def test_structured_stop_and_historical_summary_decode_without_executable_changes(construction):
    schema = response_schema(DEFAULT_CONTRACT, construction=construction)
    Draft202012Validator.check_schema(schema)
    value = stopped(construction)
    Draft202012Validator(schema).validate(value)
    original = deepcopy(value)
    decoded = decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=construction)
    assert decoded["status"] == "needs_replanning"
    assert decoded["representation_issue"] == issue() and value == original
    legacy = decode(
        encode(stopped(construction, False)), Budget(), DEFAULT_CONTRACT, construction=construction
    )
    assert legacy["status"] == "needs_replanning" and "representation_issue" not in legacy
    target = value["result"] if construction else value
    target["representation_issue"] = None
    assert "representation_issue" not in decode(
        encode(value), Budget(), DEFAULT_CONTRACT, construction=construction
    )
    target["representation_issue"] = {name: None for name in issue()}
    assert (
        decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=construction)["status"]
        == "needs_replanning"
    )


@pytest.mark.parametrize("construction", [True, False])
@pytest.mark.parametrize("defect", ["executable", "extra", "type", "missing", "wrong_stop"])
def test_diagnostic_metadata_does_not_open_the_closed_executable_grammar(construction, defect):
    value = stopped(construction)
    target = value["result"] if construction else value
    if defect == "executable":
        target["retractions"] = ["accepted.rule"]
    elif defect == "extra":
        target["representation_issue"]["declarations"] = []
    elif defect == "type":
        target["representation_issue"]["input_id"] = {"role": "adopted_rule"}
    elif defect == "missing":
        del target["representation_issue"]["source_condition"]
    else:
        target["status"] = "needs_evidence"
    with pytest.raises(ADMError):
        decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=construction)


def test_reference_matches_are_literal_only_and_unmatched_claims_remain_provider_reports():
    task_input = {
        "acquisition_contract": {"interfaces": {"policy.result": {}}},
        "owner_inputs": [{"id": "turn", "text": "Preserve unselected items."}],
    }
    result = provider_report("Provider opinion", issue(), task_input)
    assert result["authority"] == "provider_report_not_verified"
    checks = result["representation_issue"]["reference_checks"]
    assert checks == {
        "affected_symbol_in_contract": True,
        "input_id_in_task": True,
        "source_quote_in_input": True,
        "authority": "local_reference_check_only",
    }
    wrong = issue("other.symbol")
    wrong["source_condition"] = "Fabricated quotation"
    wrong["missing_distinction"] = "x" * 3000
    result = provider_report("x" * 3000, wrong, task_input)
    detail = result["representation_issue"]
    assert detail["reference_checks"]["affected_symbol_in_contract"] is False
    assert detail["reference_checks"]["source_quote_in_input"] is False
    assert detail["truncated_fields"] == ["missing_distinction"]
    assert len(detail["missing_distinction"]) == 1024 and result["truncated"]
    wrong["input_id"] = "missing"
    checks = provider_report("Opinion", wrong, task_input)["representation_issue"]["reference_checks"]
    assert checks["input_id_in_task"] is False and checks["source_quote_in_input"] is None


@pytest.mark.parametrize(
    "inputs",
    [
        None,
        {},
        [None, {"id": []}],
        [{"id": "turn", "text": {}}],
        [{"id": "turn", "text": "Preserve unselected items."}] * 2,
    ],
)
def test_unstructured_or_ambiguous_direct_task_metadata_cannot_certify_a_source_quote(inputs):
    result = provider_report("Opinion", issue(), {"owner_inputs": inputs})
    assert result["representation_issue"]["reference_checks"]["source_quote_in_input"] is None


def test_complete_proposal_null_metadata_does_not_change_decoded_candidate():
    value = {
        "format": "adm-finite-proposal/2",
        "status": "needs_evidence",
        "summary": "A fact is missing.",
        "declarations": [],
        "retractions": [],
    }
    original = decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=False)
    value["representation_issue"] = None
    assert decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=False) == original


@pytest.mark.parametrize("role", ["observation", "adopted_rule"])
def test_report_survives_episode_interaction_without_publication_retry_or_relabeling(rig, role):
    rt, gw = rig
    key, _ = setup(rt)

    def missing_condition(plan):
        plan["children"][0].update(
            objective="Preserve unselected items.",
            interfaces={"policy.result": {"kind": "function", "params": {}, "returns": BOOL}},
        )
        plan["vocabulary"] = {}

    intent = {"role": role, "basis": "Synthetic explicit intent, not independently verified truth."}
    key, uid = preparation(
        rt, gw, key=key, mutate=missing_condition, text="Preserve unselected items.", knowledge_intent=intent
    )
    # Retained tasks without the new repair policy keep their original stopping behavior.
    retained = task(rt, key, uid)
    retained["specification"]["repair_policy"]["representation_repairs"] = 0
    with rt.store.db(key) as db:
        rt.conversations.teaching.save(db, retained)
    base = rt.store.info(key)["revision_id"]
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, wire, context = ready_wire(rt)
    contract = deepcopy(context["task"]["acquisition_contract"])
    assert context["task"]["owner_inputs"][0]["knowledge_intent"] == intent
    assert "Helpers cannot recover missing state" in wire["instructions"]
    value = stopped(True)
    value["result"]["representation_issue"]["input_id"] = context["task"]["owner_inputs"][0]["id"]
    reply(rt, value)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    diag = ep["failure_diagnostics"]
    assert diag["code"] == "representation_revision_requested" and diag["checked_error"] is None
    assert diag["semantic_scope_verified"] is False and diag["automatic_replanning"] is False
    assert (
        diag["provider_report"]["representation_issue"]["reference_checks"]["source_quote_in_input"] is True
    )
    assert rt.interactions.get(key, uid)["failure_diagnostics"]["items"][0]["diagnostic"] == diag
    assert ep["draft"]["declarations"] == {} and ep["body"]["task"]["acquisition_contract"] == contract
    for _ in range(3):
        rt.learning.tick()
    assert rt.learning.episode(key, ep["id"])["usage"]["calls"] == 1
    assert rt.store.info(key)["revision_id"] == base
    assert query(rt, key, "quota.ceiling")["value"] == 2


@pytest.mark.parametrize("domain", ["routing", "retention"])
def test_conditional_output_preserves_unknown_in_two_unrelated_domains(rig, domain):
    rt, gw = rig
    symbol = domain + ".requirement"
    inputs = {"kind": "enum", "values": ["applies", "does_not_apply", "unknown"]}
    outputs = {"kind": "enum", "values": ["change", "preserve", "conditional"]}

    def plan(value):
        value["children"][0].update(
            objective="Change exactly when the supplied condition applies; preserve otherwise. If unknown, retain the conditional obligation without deciding it.",
            interfaces={symbol: {"kind": "function", "params": {"condition": inputs}, "returns": outputs}},
        )
        value["vocabulary"] = {}

    key, uid = preparation(
        rt,
        gw,
        mutate=plan,
        text=f"Retain this {domain} policy: change when the condition applies, preserve when it does not, and leave the obligation conditional when unknown.",
    )
    t = task(rt, key, uid)
    spec = specification(t, {}, None, None)
    assert INSTRUCTIONS in spec["instructions"]
    for version in ("adm-teaching-preparation/34", "adm-teaching-preparation/35"):
        assert version in ASSESSED_PROMPT_FORMATS
    pump(rt, key, uid, lambda _: has_ready(rt))
    expr = {
        "op": "if",
        "condition": {
            "op": "eq",
            "args": [
                {"op": "var", "name": "condition"},
                {"op": "literal", "value": "unknown", "type": inputs},
            ],
        },
        "then": {"op": "literal", "value": "conditional", "type": outputs},
        "else": {
            "op": "if",
            "condition": {
                "op": "eq",
                "args": [
                    {"op": "var", "name": "condition"},
                    {"op": "literal", "value": "applies", "type": inputs},
                ],
            },
            "then": {"op": "literal", "value": "change", "type": outputs},
            "else": {"op": "literal", "value": "preserve", "type": outputs},
        },
    }
    reply(
        rt,
        {
            "format": "adm-construction/1",
            "result": {
                "status": "draft",
                "definitions": {symbol: {"body": wire_expression(expr)}},
                "declarations": [],
                "discard": [],
                "retractions": [],
                "summary": "Authored conditional fixture",
            },
        },
    )
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert done["execution"]["steps"][0]["status"] == "accepted"
    for value, expected in zip(inputs["values"], outputs["values"], strict=True):
        result = rt.query(
            key,
            {
                "op": "evaluate",
                "module": domain,
                "expression": {
                    "op": "call",
                    "function": symbol,
                    "args": {"condition": {"op": "literal", "value": value, "type": inputs}},
                },
            },
        )
        assert result["result"]["value"] == expected
