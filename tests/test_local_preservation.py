import json
from uuid import uuid4

import pytest

from awm_adm.engine import Budget, Instance, validate_snapshot
from awm_adm.engine.acquisition import AcquisitionError, validate_contract
from awm_adm.learning.compute import compute
from awm_adm.learning.preservation import bodies, selected_model
from awm_adm.runtime.protocol import pack, unpack
from awm_adm.teaching.dependencies import preserve_dependents

from .ported.helpers import call, function, integer, literal
from .test_teaching_revision import update


def setup(count):
    declarations = {"quota.ceiling": function({}, integer(0, 5), literal(2))}
    declarations.update(
        {f"quota.copy_{i}": function({}, integer(0, 5), call("quota.ceiling")) for i in range(count)}
    )
    inst = Instance({"profile": "finite-v0", "declarations": declarations}, mode="forward")
    header = {"kind": "function", "params": {}, "returns": integer(0, 5)}
    plan = {"children": [{"kind": "correction", "interfaces": {"quota.ceiling": header}}]}
    pinned = preserve_dependents(inst.model, plan, Budget())[0]
    contract = validate_contract(
        {
            "profile": "adm-acquisition/1",
            "required_symbols": ["quota.ceiling"],
            "allowed_helpers": [],
            "interfaces": {"quota.ceiling": header},
            "allowed_retractions": [],
            "max_declarations": 32,
            "max_bytes": 65536,
        }
    )
    body = {
        "construction": True,
        "task": {
            "acquisition_contract": contract,
            "preserve_declarations": pinned,
            "preservation_profile": "adm-local-preservation/1",
        },
    }
    return inst, plan, body


def test_local_closure_larger_than_provider_batch_is_rechecked_atomically():
    inst, plan, body = setup(48)
    snapshot = pack(inst.export_snapshot())
    assert len(body["task"]["preserve_declarations"]) == 48
    assert list(plan["children"][0]["interfaces"]) == ["quota.ceiling"]
    retained = bodies(body, inst.model, body["task"]["acquisition_contract"], Budget())
    selected, scope = selected_model(inst.model, body["task"]["acquisition_contract"], Budget())
    assert list(selected["declarations"]) == ["quota.ceiling"]
    assert not scope["model_complete"] and scope["accepted_count"] == 49
    task = {
        "operation": "learning_decode",
        "snapshot": snapshot,
        "body": body,
        "outcome": {"text": json.dumps(update())},
        "candidate_id": str(uuid4()),
        "provenance": {"fixture": "offline"},
    }
    decoded = compute(task, Budget(10000000, 60))
    assert decoded["status"] == "complete", decoded
    assert len(decoded["preview"]["declarations"]) == 1
    assert decoded["local_preservation"]["count"] == 48
    admitted = compute(
        {
            **task,
            "operation": "learning_admit",
            "current_snapshot": snapshot,
            "context": inst.info(),
            "receipt_sequence": 1,
            "package": decoded["package"],
        },
        Budget(10000000, 60),
    )
    assert admitted["status"] == "accepted", admitted
    checked = validate_snapshot(unpack(admitted["snapshot"]))
    for symbol, old in retained.items():
        assert checked["model"].declaration(symbol) == old
        assert checked["model"].evaluate(call(symbol))["value"] == 3
    assert not admitted["effects"]["removed"]


def test_preservation_pins_cannot_be_stale_or_provider_authored():
    inst, _, body = setup(1)
    body["task"]["preserve_declarations"]["quota.copy_0"] = "sha256:" + "0" * 64
    with pytest.raises(AcquisitionError, match="construction base"):
        bodies(body, inst.model, body["task"]["acquisition_contract"], Budget())


def test_large_local_candidate_does_not_expand_provider_or_receipt_transport():
    from awm_adm.engine import build_candidate
    from awm_adm.engine.candidates import CandidatePackage
    from awm_adm.engine.candidates import unpack as unpack_candidate
    from awm_adm.engine.errors import ResourceLimit
    from awm_adm.learning.preservation import expand
    from awm_adm.runtime.resume import owned_instance

    inst, _, body = setup(5000)
    checked = validate_snapshot(
        inst.export_snapshot(large=True, budget=Budget(100000000, 120)), budget=Budget(100000000, 120)
    )
    retained = bodies(body, inst.model, body["task"]["acquisition_contract"], Budget())
    authored = build_candidate(
        inst.model,
        {"quota.ceiling": function({}, integer(0, 5), literal(3))},
        candidate_id="authored",
        evidence=[
            {
                "artifact_kind": "evidence",
                "evidence_kind": "synthetic_fixture",
                "origin": "offline fixture",
                "scope": "Synthetic requirement",
                "content": {},
            }
        ],
    )
    assert len(authored.envelope) < 4096
    complete = expand(authored, checked, retained, Budget(100000000, 120))
    assert len(unpack_candidate(complete)[0]["proposals"]) == 5001
    # The receiver-only aggregate type cannot widen the external package reader.
    with pytest.raises(ResourceLimit):
        unpack_candidate(CandidatePackage(complete.envelope, complete.attachments))
    resumed = owned_instance(checked, inst.info(), 1)
    resumed.receive(complete, review_required=False)
    assert resumed.decide_next(budget=Budget(100000000, 120))["status"] == "accepted"
    assert len(resumed.model.index) == 5001
    for symbol in ("quota.copy_0", "quota.copy_4999"):
        assert resumed.model.declaration(symbol) == inst.model.declaration(symbol)
        assert resumed.model.evaluate(call(symbol))["value"] == 3
