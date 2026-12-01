"""Portable descriptive evidence, dependency invalidation and bounded discovery."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Instance, validate_snapshot
from awm_adm.engine.artifacts import digest
from awm_adm.engine.data import encode
from awm_adm.language.models import Vocabulary
from awm_adm.language.parser import catalog
from awm_adm.teaching.capabilities import index, publish
from awm_adm.teaching.cases import capture, execute

from .test_representation_repair import checked, mapping
from .test_task_cases import model


def described(description="Retain untouched documents; change only selected material."):
    instance = Instance(model({"op": "var", "name": "selected"}).document())
    coverage = checked([mapping()])
    suite = capture(coverage)
    body = {
        "task": {
            "task_cases": suite,
            "condition_coverage": coverage,
            "description": description,
            "acquisition_contract": {"required_symbols": ["policy.result"]},
        }
    }
    record = execute(instance.model, suite, coverage, instance.info(), Budget())
    before = instance.info()
    publish(instance, body, {"inputs": [{"knowledge_intent": {"role": "observation"}}]}, record, Budget())
    assert instance.info()["theory_version"] == before["theory_version"]
    assert instance.info()["support_root"] != before["support_root"]
    return instance


def test_opaque_snapshot_roundtrip_preserves_exact_metadata_and_no_proof_authority():
    instance = described()
    exported = instance.export_snapshot()
    first = validate_snapshot(exported, budget=Budget())
    imported = Instance.restore(exported)
    second = validate_snapshot(imported.export_snapshot(), budget=Budget())
    assert first["support"] == second["support"]
    a, b = index(first, Budget()), index(second, Budget())
    assert a == b
    desc = b["rows"]["policy.result"]["descriptions"][0]
    assert desc["knowledge_intent_roles"] == ["observation"]
    assert desc["recorded_case_status"] == "passed"
    assert desc["case_assurance"] == "historical_record" and desc["semantic_scope_verified"] is False
    assert desc["human_review"] == "not_established"
    # Ordinary snapshots and whole-model validation remain the authority.
    assert imported.model.call("policy.result", {"selected": False})["value"] is False


def test_metadata_free_model_and_missing_or_forged_description_do_not_claim_checks():
    instance = Instance(model({"op": "var", "name": "selected"}).document())
    checked_model = validate_snapshot(instance.export_snapshot(), budget=Budget())
    assert index(checked_model, Budget())["rows"]["policy.result"]["status"] == "unavailable"
    described_model = validate_snapshot(described().export_snapshot(), budget=Budget())
    # Inspect a malformed opaque profile without granting its claimed authority.
    from awm_adm.engine.data import read_json, thaw
    from awm_adm.teaching.capabilities import describe

    origin = thaw(read_json(described_model["blobs"][described_model["support"]["policy.result"]]))
    blobs = dict(described_model["blobs"])
    for key in origin["evidence"]:
        note = thaw(read_json(blobs[key]))
        if note["content"]["profile"] == "adm-capability-description/1":
            note["content"]["semantic_scope_verified"] = True
            blobs[key] = encode(note)
    assert describe(described_model["model"], "policy.result", origin, blobs, Budget())["status"] == "invalid"


def test_description_aware_discovery_and_replay_bind_support():
    data = validate_snapshot(described().export_snapshot(), budget=Budget())
    cap = index(data, Budget())
    m = data["model"]
    selected = catalog(
        m, Vocabulary().model_dump(), Budget(), utterance="untouched documents", capabilities=cap
    )
    assert selected["selection"]["capability_discovery"]["matched"] == 1
    from awm_adm.teaching.capability_models import CapabilityDiscovery

    CapabilityDiscovery.model_validate(selected["selection"]["capability_discovery"])
    assert selected["declarations"]["policy.result"]["capability"]["purpose"].startswith("Retain")
    assert (
        catalog(m, Vocabulary().model_dump(), Budget(), selection=selected["selection"], capabilities=cap)
        == selected
    )
    bad = deepcopy(cap)
    bad["support_root"] = digest(b"changed")
    with pytest.raises(Exception, match="descriptions changed"):
        catalog(m, Vocabulary().model_dump(), Budget(), selection=selected["selection"], capabilities=bad)


def test_description_match_beyond_first_256_and_shared_disclosure_bound():
    from awm_adm.language.selection import select

    entries = {
        f"component.f{i:05d}": {"kind": "function", "params": {}, "returns": {"kind": "bool"}}
        for i in range(65536)
    }
    entries["component.f65000"]["capability"] = {"purpose": "Retain untouched manuscripts"}
    view, _, _, binding = select(
        entries,
        Vocabulary().model_dump(),
        [],
        "root",
        Budget(),
        utterance="manuscripts",
        discovery={"profile": "adm-capability-discovery/1", "support_root": "support"},
    )
    assert next(iter(view)) == "component.f65000"
    assert len(view) <= 256 and len(encode(view)) < 262144
    assert binding["capability_discovery"]["scanned"] == 65536
    assert not binding["complete"]


def test_abbreviated_descriptions_remain_explicit():
    data = validate_snapshot(described("x" * 2100).export_snapshot(), budget=Budget())
    description = index(data, Budget())["rows"]["policy.result"]["descriptions"][0]
    assert len(description["purpose"]) == 2000
    assert description["fields_abbreviated"] == ["purpose"]
    selected = catalog(data["model"], Vocabulary().model_dump(), Budget(), capabilities=index(data, Budget()))
    assert selected["declarations"]["policy.result"]["capability"]["fields_abbreviated"] == ["purpose"]


def test_nested_input_meaning_uses_checked_record_paths():
    from awm_adm.teaching.compute import Headers
    from awm_adm.teaching.coverage import check

    boolean = {"kind": "bool"}
    instance = Instance(
        {
            "profile": "finite-v0",
            "declarations": {
                "policy.result": {
                    "kind": "function",
                    "params": {"item": {"kind": "record", "fields": {"selected": boolean}}},
                    "returns": boolean,
                    "body": {"op": "literal", "value": True},
                }
            },
        }
    )
    row = mapping()
    row.update(
        input_paths=["item/selected"],
        cases=[
            {"inputs_json": '{"item":{"selected":false}}', "result_json": "true"},
            {"inputs_json": '{"item":{"selected":true}}', "result_json": "true"},
        ],
    )
    header = {k: v for k, v in instance.model.declaration("policy.result").items() if k != "body"}
    p = {"children": [{"interfaces": {"policy.result": header}, "input_ids": ["turn"]}]}
    coverage = check(
        [row],
        p,
        [{"id": "turn", "text": row["source_quote"]}],
        Headers(instance.model, {"policy.result": header}, Budget()),
        instance.model,
        Budget(),
    )
    suite = capture(coverage)
    record = execute(instance.model, suite, coverage, {}, Budget())
    publish(
        instance,
        {
            "task": {
                "task_cases": suite,
                "condition_coverage": coverage,
                "description": "Nested input",
                "acquisition_contract": {"required_symbols": ["policy.result"]},
            }
        },
        None,
        record,
        Budget(),
    )
    data = validate_snapshot(instance.export_snapshot(), budget=Budget())
    description = index(data, Budget())["rows"]["policy.result"]["descriptions"][0]
    assert description["inputs"][0]["meaning"] == [row["condition"]]


@pytest.mark.parametrize(
    "corruption",
    [
        "check_type",
        "check_count",
        "suite_binding",
        "coverage_type",
        "check_status",
        "input_type",
        "condition_reference",
    ],
)
def test_imported_malformed_optional_metadata_does_not_break_discovery(corruption):
    from awm_adm.engine.data import read_json, thaw

    instance = described()
    origin = thaw(read_json(instance._blobs[instance._support["policy.result"]]))
    notes = {key: thaw(read_json(instance._blobs[key])) for key in origin["evidence"]}
    shared_id, shared = next(
        (k, v) for k, v in notes.items() if v["content"]["profile"] == "adm-capability-task/1"
    )
    content = shared["content"]
    if corruption == "check_type":
        content["case_check"] = ["not a check record"]
    elif corruption == "check_count":
        content["case_check"]["total"] += 1
    elif corruption == "suite_binding":
        content["suite"]["digest"] = digest(b"wrong suite")
    elif corruption == "coverage_type":
        content["coverage"] = ["not condition coverage"]
    elif corruption == "check_status":
        content["case_check"]["status"] = "not_applicable"
    replacement = instance._put(instance._blobs, shared)
    origin["evidence"] = [replacement if k == shared_id else k for k in origin["evidence"]]
    description_id, description = next(
        (k, v) for k, v in notes.items() if v["content"]["profile"] == "adm-capability-description/1"
    )
    description["content"]["shared_task_artifact"] = replacement
    if corruption == "input_type":
        description["content"]["inputs"][0]["type"] = {"kind": "int", "min": 0, "max": 1}
    elif corruption == "condition_reference":
        description["content"]["condition_indexes"] = [99]
    replacement = instance._put(instance._blobs, description)
    origin["evidence"] = [replacement if k == description_id else k for k in origin["evidence"]]
    instance._support["policy.result"] = instance._put(instance._blobs, origin)
    # These are valid opaque evidence artifacts in a fully validated snapshot.
    restored = Instance.restore(instance.export_snapshot())
    data = validate_snapshot(restored.export_snapshot(), budget=Budget())
    caps = index(data, Budget())
    assert caps["rows"]["policy.result"]["status"] == "invalid"
    selected = catalog(data["model"], Vocabulary().model_dump(), Budget(), capabilities=caps)
    assert "policy.result" in selected["declarations"]
    assert restored.model.call("policy.result", {"selected": True})["value"] is True


def test_bounded_disclosure_keeps_header_when_optional_description_does_not_fit():
    data = validate_snapshot(described("Long purpose " * 160).export_snapshot(), budget=Budget())
    caps = index(data, Budget())
    selected = catalog(
        data["model"],
        Vocabulary().model_dump(),
        Budget(),
        utterance="policy.result",
        capabilities=caps,
        max_bytes=4096,
    )
    header = selected["declarations"]["policy.result"]
    assert header["kind"] == "function" and header["params"] == {"selected": {"kind": "bool"}}
    assert "capability" not in header
    assert header["capability_omitted"] == "disclosure_byte_bound"
    assert selected["selection"]["capability_discovery"]["descriptions_omitted"] == 1
    assert len(encode(selected)) <= 4096
    assert (
        catalog(
            data["model"],
            Vocabulary().model_dump(),
            Budget(),
            capabilities=caps,
            selection=selected["selection"],
        )
        == selected
    )


def test_unchanged_body_with_changed_dependency_has_only_historical_case_assurance():
    from awm_adm.engine import admit

    boolean = {"kind": "bool"}
    document = {
        "profile": "finite-v0",
        "declarations": {
            "policy.helper": {
                "kind": "function",
                "params": {"selected": boolean},
                "returns": boolean,
                "body": {"op": "var", "name": "selected"},
            },
            "policy.result": {
                "kind": "function",
                "params": {"selected": boolean},
                "returns": boolean,
                "body": {
                    "op": "call",
                    "function": "policy.helper",
                    "args": {"selected": {"op": "var", "name": "selected"}},
                },
            },
        },
    }
    instance = Instance(document)
    coverage = checked([mapping()])
    suite = capture(coverage)
    record = execute(instance.model, suite, coverage, instance.info(), Budget())
    publish(
        instance,
        {
            "task": {
                "task_cases": suite,
                "condition_coverage": coverage,
                "description": "Pass through the helper's decision",
                "acquisition_contract": {"required_symbols": ["policy.result"]},
            }
        },
        None,
        record,
        Budget(),
    )
    data = validate_snapshot(instance.export_snapshot(), budget=Budget())
    changed = deepcopy(document)
    changed["declarations"]["policy.helper"]["body"] = {
        "op": "not",
        "args": [{"op": "var", "name": "selected"}],
    }
    revised = admit(changed).model
    assert revised.declaration("policy.result") == instance.model.declaration("policy.result")
    assert revised.declaration_digest("policy.result") != instance.model.declaration_digest("policy.result")
    # Exercise applicability against a different dependency closure, without
    # claiming that these historical origins were re-admitted or published.
    data["model"] = revised
    retained = index(data, Budget())["rows"]["policy.result"]
    assert retained["status"] == "invalid" and not retained["descriptions"]
    assert record["status"] == "passed"  # The original record remains historical.
    assert execute(revised, suite, coverage, {}, Budget())["status"] == "mismatch"
