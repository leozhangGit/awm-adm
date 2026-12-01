"""Executable provenance and explicitly mapped extraction remain distinct.

Synthetic recorded replies only. No application-specific interpretation rules.
"""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget
from awm_adm.runtime.protocol import dumps
from awm_adm.teaching.compute import compute
from awm_adm.teaching.material_guidance import INPUTS, MATERIAL, SHARED_SCOPE
from awm_adm.teaching.prompt import specification
from awm_adm.teaching.provider_format import REUSE_TEMPORAL_PROFILE, response_schema

from .interaction_support import reply
from .teaching_wire import assessed_reply, covered_reply, measured_reply, temporal_reply
from .temporal_support import catalog
from .test_application import app_runtime as app_runtime
from .test_direct_ask import recorded
from .test_learning_service import rig as rig
from .test_teaching_format import proposed, task


def manifest():
    return {
        "profile": "awm-adm-teaching-materials/1",
        "entries": [{"id": "original", "input_ids": ["turn-one"], "source_id": "supplied"}],
        "evidence_group": "supplied",
    }


def capability():
    value = assessed_reply(temporal_reply(proposed(), manifest()), ["turn-one"])
    value["profile"] = REUSE_TEMPORAL_PROFILE
    value["plan"]["children"][0]["reuse_symbols"] = []
    return value


def check(value):
    return compute(
        {**task(value), "reply_format": REUSE_TEMPORAL_PROFILE, "material_manifest": manifest()},
        Budget(1000000, 5),
    )


@pytest.mark.parametrize("kind", ["capability", "facts", "mixed", "capability_with_extraction"])
def test_explicit_routes_pass_without_adding_or_removing_extraction(kind):
    value = capability()
    child = value["plan"]["children"][0]
    if kind != "capability":
        value["plan"]["evidence_scope"] = catalog()
        if kind == "mixed":
            child = deepcopy(child)
            value["plan"]["children"].append(child)
        child["material"] = {"material_ids": ["original"]}
        if kind in {"facts", "mixed"}:
            value["plan"]["kind"] = kind
            child.update(kind="facts", interfaces=[])
        if kind == "facts":
            value["plan"].update(types=[], aliases=[], parameters=[], value_aliases=[])
    original = deepcopy(value)
    result = check(value)
    assert value == original and "failure" not in result, result
    children = result["plan"]["children"]
    assert [c["input_ids"] for c in children] == [["turn-one"]] * len(children)
    assert [c["interfaces"] != {} for c in children] == (
        [True, False] if kind == "mixed" else [kind != "facts"]
    )
    assert result["material_bindings"] == (
        [[]] if kind == "capability" else [[], ["original"]] if kind == "mixed" else [["original"]]
    )
    for c in children:
        if c["material"]:
            assert c["material"]["projection"] == catalog()
            assert c["material"]["sources"][0]["allow_external"] is False


@pytest.mark.parametrize("missing", [True, False])
def test_cross_field_errors_keep_rejection_and_only_expose_safe_paths(missing):
    value = capability()
    if missing:
        child = value["plan"]["children"][0]
        # Contents and material identity must not appear in diagnostics.
        child["objective"] = "PRIVATE_SOURCE_CONTENT"
        child["material"] = {"material_ids": ["PRIVATE_REFERENCE"]}
        value["plan"]["children"].append(deepcopy(child))
    else:
        value["plan"]["evidence_scope"] = catalog()
    original = deepcopy(value)
    result = check(value)
    assert value == original
    assert "plan" not in result and "reply" not in result
    failure = result["failure"]
    assert failure["code"] == ("shared_projection_required" if missing else "unused_shared_projection")
    assert failure["stage"] == "sources"
    assert failure["issues"][0]["path"] == ["plan", "evidence_scope"]
    assert [i["path"] for i in failure["issues"][1:]] == (
        [["plan", "children", i, "material"] for i in (0, 1)] if missing else []
    )
    assert "internal preparation error" in failure["message"]
    assert "PRIVATE" not in dumps(failure).decode()
    assert len(dumps(failure)) < 4096


@pytest.mark.parametrize("selected", [False, True])
def test_instructions_and_fields_explain_provenance_without_requiring_extraction(selected):
    source = {"objective": "Observed bounded behavior", "inputs": []}
    if selected:
        source["material_manifest"] = manifest()
    spec = specification(source, {}, {}, None)
    assert INPUTS in spec["instructions"] and MATERIAL in spec["instructions"]
    plan = spec["schema"]["properties"]["plan"]["anyOf"][0]["properties"]
    fields = plan["children"]["items"]["properties"]
    assert fields["input_ids"]["description"].startswith(INPUTS)
    assert fields["material"]["description"].startswith(MATERIAL)
    if selected:
        assert plan["evidence_scope"]["description"].startswith(SHARED_SCOPE)
        assert "Only for requested scalar evidence extraction" in spec["instructions"]
        assert "For extraction, select originals" in spec["instructions"]
    for term in ("a-team", "nvidia", "voyager", "gpt-", "claude"):
        assert term not in dumps(spec["schema"]).decode().lower()
    # These are descriptions of the same fields, not new provider permissions.
    assert fields["material"]["anyOf"][1] == {"type": "null"}
    assert fields["input_ids"]["type"] == "array"
    assert (
        response_schema(temporal_evidence=selected, reaffirmation=True, coverage=True, measured=True)
        == spec["schema"]
    )


def test_bad_selection_is_durable_without_clarification_publication_or_retry(rig):
    rt, gw = rig
    key = rt.create("Observed behavior routing")["id"]
    recorded(rt, gw, {})
    before = rt.store.info(key)
    item = rt.interactions.submit(
        key,
        "teach",
        {
            "text": "Retain the inspected finite behavior.",
            "idempotency_key": "one-routing-check",
            "knowledge_intent": {"role": "observation", "basis": "Synthetic scoped inspection"},
        },
    )
    retained = rt.conversations.teaching.get(key, item["id"])
    value = capability()
    child = value["plan"]["children"][0]
    child["input_ids"] = [retained["inputs"][0]["id"]]
    child["material"] = {"material_ids": [retained["material_manifest"]["entries"][0]["id"]]}
    assert rt.conversations.teaching.tick()
    value = measured_reply(covered_reply(value, retained["inputs"]))
    reply(rt, value)  # Send the authored current envelope unchanged.
    assert rt.conversations.tick()
    result = rt.interactions.get(key, item["id"])
    assert result["status"] == "failed" and result["failure_code"] == "invalid_preparation"
    failure = result["failure_diagnostics"]
    assert failure["code"] == "shared_projection_required"
    task_result = rt.conversations.teaching.get(key, item["id"])
    assert task_result["failure_diagnostics"] == failure
    assert task_result["execution_authorized"] is False and task_result["specification"] is None
    assert task_result["inputs"] == retained["inputs"]
    assert rt.store.info(key) == before and not rt.sources.versions(key)
    with rt.store.db(key) as db:
        for table in ("episodes", "learning_receipts", "chat_questions"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert rt.learning.usage()["calls"] == 1
    assert not rt.conversations.tick() and rt.learning.claim() is None
    assert rt.learning.usage()["calls"] == 1
