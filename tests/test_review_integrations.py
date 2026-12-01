"""Optional repair context, channel limits and native preparation diagnostics."""

import base64
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from awm_adm_plugin.work import present

from awm_adm.engine import Budget, admit
from awm_adm.language.parser import catalog
from awm_adm.learning.diagnostics import InputCapacityExceeded
from awm_adm.llm_limits import CallPolicy, capture
from awm_adm.teaching.representation_repair import advance, prepare_request
from awm_adm.work_limits import WorkPolicy

from .interaction_support import proposal
from .test_application import app_runtime as app_runtime
from .test_application import client, tank
from .test_direct_ask import interpreted, recorded
from .test_learning_service import rig as rig
from .test_preparation_review import assess, candidate, resource_reply
from .test_service_settings import change
from .test_work_limits import clarify


@pytest.mark.parametrize("teach_messages", [1, 8])
def test_ask_clarifications_keep_their_own_bound_and_no_work_after_refusal(rig, teach_messages):
    rt, gw = rig
    change(rt, model_work=WorkPolicy(teach_messages=teach_messages).model_dump())
    key = tank(rt)
    recorded(rt, gw, proposal(status="needs_clarification", clarification="Which quantity?"))
    previous = None
    for index in range(4):
        previous = interpreted(
            rt, gw, key, f"Clarification {index}", reply_to=previous["id"] if previous else None
        )
        assert rt.interactions.get(key, previous["id"])["status"] == "needs_input"
    before = rt.learning.usage()
    with client(rt) as http:
        response = http.post(f"/api/v1/adms/{key}/ask", json={"text": "Fifth", "reply_to": previous["id"]})
    assert response.status_code == 422
    detail = response.json()["details"]
    assert (detail["required"], detail["limit"], detail["scope"]) == (5, 4, "ask_clarification")
    assert not detail["provider_call_dispatched"]
    assert rt.learning.usage() == before
    with rt.store.db(key) as db:
        assert db.execute("SELECT count(*) FROM direct_interactions").fetchone()[0] == 4


def test_teach_clarifications_still_obey_the_configured_limit(rig):
    rt, gw = rig
    change(rt, model_work=WorkPolicy(teach_messages=1).model_dump())
    key = rt.create("Configured Teach scope")["id"]
    recorded(rt, gw, {})
    first = rt.interactions.submit(key, "teach", {"text": "A finite decision"})
    clarify(rt)
    before = rt.learning.usage()
    with client(rt) as http:
        response = http.post(f"/api/v1/adms/{key}/teach", json={"text": "Details", "reply_to": first["id"]})
    assert response.status_code == 422
    assert (response.json()["details"]["required"], response.json()["details"]["limit"]) == (2, 1)
    assert rt.learning.usage() == before


@pytest.mark.parametrize("sizes", [None, (3, 48, 18, 3, 5, 7, 3, 3), (65536, 65536)])
def test_native_projection_preserves_actual_receiver_assessment_and_authority(sizes):
    assessment = assess(resource_reply(candidate(*sizes) if sizes else None))["reply"]["assessment"]
    result = present(
        SimpleNamespace(view=lambda model: model),
        {"mode": "backward"},
        "work",
        {
            "kind": "teach",
            "revision": "synthetic",
            "result": {"status": "unsupported", "preparation_assessment": assessment},
        },
    )
    assert result["preparation_assessment"] == assessment
    assert result["preparation_assessment_omitted"] is None
    assert result["checked_outcome"] is None
    assert result["state"] == "unsupported"


@pytest.fixture
def repair_context():
    labels = [f"value_{i:02d}_" + "x" * 32 for i in range(64)]
    enum = {"kind": "enum", "values": labels}
    declarations = {
        f"sample.function_{i:03d}": {
            "kind": "function",
            "params": {},
            "returns": enum,
            "body": {"op": "literal", "value": labels[0], "type": enum},
        }
        for i in range(100)
    }
    admitted = admit({"profile": "finite-v0", "declarations": declarations}, budget=Budget(10_000_000, 30))
    assert admitted.status == "accepted"
    limits = CallPolicy(max_input_tokens=128000)
    original = {
        "id": "child",
        "input_ids": ["turn"],
        "objective": "Preserve the supplied condition.",
        "interfaces": {},
        "condition_coverage": {"conditions": [{"source_quote": "Preserve unselected items."}]},
    }
    task = {
        "id": "task",
        "objective": original["objective"],
        "inputs": [{"id": "turn", "text": "Preserve unselected items." + "x" * 56000}],
        "specification": {"children": [original]},
        "execution": {
            "context": {"revision_id": "synthetic"},
            "llm_limits": capture(limits, 4),
            "deadline_ms": 9999999999999,
        },
    }
    step = {
        "id": "child",
        "representation_repair": {
            "status": "queued",
            "diagnostic": {"source_condition": "Preserve unselected items."},
            "operation_id": "repair",
        },
    }
    selected_sizes, reservations, persisted = [], [], []
    requirements = {"fixture": "Mandatory independent requirement"}
    material = [{"input_id": "turn", "digest": "synthetic-original"}]

    def compute(key, work, operation, **options):
        size = options.get("context_bytes", 262144)
        selected_sizes.append(size)
        return {
            "catalog": catalog(admitted.model, {}, Budget(10_000_000, 30), max_bytes=size),
            "requirements": requirements,
            "checked_capacity": {"authority": "local_structural_check"},
        }

    def reserve(body, **kwargs):
        assert body["input_estimate"] <= body["limits"]["max_input_tokens"]
        reservations.append(body)
        return "one-grant"

    conn = {
        "provider": "recorded",
        "model": "fixture",
        "capabilities": ["json_schema", "recursive_refs"],
        "id": "connection",
        "version": 1,
        "configuration_digest": "synthetic",
    }
    execution = SimpleNamespace(
        valid=lambda *args, **kwargs: conn,
        t=SimpleNamespace(compute=compute),
        rt=SimpleNamespace(
            sources=SimpleNamespace(policy=lambda key: None),
            config=SimpleNamespace(server=SimpleNamespace(max_body_bytes=2_000_000)),
        ),
        s=SimpleNamespace(intake=SimpleNamespace(disclosed=lambda *args: material)),
        learning=SimpleNamespace(reserve=reserve),
        persist=lambda *args: persisted.append(deepcopy(step)),
    )
    return execution, task, step, selected_sizes, reservations, persisted, requirements, material


def test_representation_repair_fits_optional_context_before_one_reservation(repair_context):
    execution, task, step, sizes, reservations, persisted, requirements, material = repair_context
    before = deepcopy(task)
    with pytest.raises(InputCapacityExceeded):
        prepare_request(execution, "model", task, step, 262144)
    sizes.clear()
    assert advance(execution, "model", task, step)
    assert len(sizes) >= 2 and sizes[0] == 32000 and sizes[-1] < sizes[0]
    assert len(reservations) == 1
    wire = json.loads(base64.b64decode(reservations[0]["wire"]))
    context = json.loads(wire["input"][0]["content"])
    assert context["inputs"] == task["inputs"]
    assert context["owner_requirements"] == requirements
    assert context["supplied_material"] == material
    assert context["representation_repair"]["original_child"] == task["specification"]["children"][0]
    assert (
        context["representation_repair"]["completed_diagnostic"]
        == step["representation_repair"]["diagnostic"]
    )
    assert not context["accepted_catalog"]["selection"]["complete"]
    assert step["representation_repair"]["grant_id"] == "one-grant"
    assert len(persisted) == 2 and task == before


def test_mandatory_repair_context_never_truncates_or_reserves_when_it_cannot_fit(repair_context):
    execution, task, step, sizes, reservations, persisted, _, _ = repair_context
    task["inputs"][0]["text"] += "x" * 100000
    before = deepcopy(task)
    with pytest.raises(InputCapacityExceeded) as error:
        advance(execution, "model", task, step)
    assert sizes[-1] == 1024
    assert (
        error.value.diagnostic["required_input_reservation"]
        > error.value.diagnostic["available_input_reservation"]
    )
    assert not reservations and not persisted
    assert step["representation_repair"]["status"] == "queued" and task == before
