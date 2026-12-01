"""Large repair diagnostics retain checked failures; provider stops remain distinct."""

import json
from copy import deepcopy

import pytest

from awm_adm.engine import construction_format, provider_format
from awm_adm.engine.acquisition import DEFAULT_CONTRACT
from awm_adm.engine.budget import Budget
from awm_adm.engine.data import encode
from awm_adm.engine.diagnostics import OUTPUT_LIMIT, bounded, capture
from awm_adm.engine.errors import ADMError
from awm_adm.learning.feedback import RepairContextUnavailable, pack, require_complete
from awm_adm.providers.acquisition_format import decode, response_schema
from awm_adm.providers.wire import specification

from .interaction_support import reply
from .test_application import app_runtime as app_runtime
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_attempt_policy import many, partial, ready_wire
from .test_learning_service import rig as rig


def checked_error():
    return {
        "code": "draft_incomplete",
        "message": "Private draft needs additional definitions",
        "context": {"missing_symbols": ["math.last"], "missing_dependencies": ["math.helper"]},
    }


@pytest.mark.parametrize("padding", ["x" * 19000, ('\\"\n' + "温度") * 5000])
def test_combined_encoded_bound_never_drops_checked_failure(padding):
    diagnostic = {**capture(padding, semantic=True), "error": checked_error()}
    assert bounded(diagnostic)["omitted"] is True
    result = pack(diagnostic)
    assert result["error"] == checked_error()
    assert result["output_digest"] == diagnostic["output_digest"]
    assert len(encode(result)) <= OUTPUT_LIMIT
    assert result["excerpt_truncated"] is True
    assert diagnostic["output_excerpt"].startswith(result["output_excerpt"])
    require_complete([result])


def test_short_diagnostics_preserve_checked_counterexample_and_complete_excerpt():
    error = {
        "code": "invalid_ir",
        "message": "Assertion has a counterexample",
        "context": {"counterexample": {"n": 3}},
    }
    diagnostic = {**capture('a small "quoted" response'), "error": error}
    result = pack(diagnostic)
    assert result["error"] == error
    assert result["output_excerpt"] == diagnostic["output_excerpt"]
    assert result["excerpt_truncated"] is False


@pytest.mark.parametrize(
    "missing",
    [
        {"omitted": True, "digest": "retained-digest", "bytes": 18833},
        {"error": {"omitted": True, "digest": "retained-digest", "bytes": 18833}},
        {"error": {"code": "invalid_ir", "context": {"counterexample": "x" * 20000}}},
    ],
)
def test_mandatory_feedback_cannot_be_silently_shortened(missing):
    result = pack(missing)
    assert len(encode(result)) <= OUTPUT_LIMIT
    with pytest.raises(RepairContextUnavailable) as caught:
        require_complete([result])
    assert caught.value.diagnostic["provider_call_dispatched"] is False
    assert caught.value.diagnostic["scope"] == "internal_repair_context"


def test_large_progressive_outputs_reach_third_wire_with_checked_errors(rig):
    rt, gw = rig
    key, uid = preparation(rt, gw, mutate=many)
    before = rt.store.info(key)["revision_id"]
    for indices in (range(4), range(4, 7)):
        pump(rt, key, uid, lambda _: has_ready(rt))
        value = partial(indices)
        # Verbose valid JSON without enlarging the evidence summary itself.
        output = json.dumps(value, indent=2) + "\n" + " " * 20000
        job = rt.learning.claim()
        rt.learning.authorize(job["grant_id"], job["lease"])
        rt.learning.outcome(
            job["grant_id"],
            job["lease"],
            {
                "status": "succeeded",
                "text": output,
                "usage": {"input_tokens": 100, "output_tokens": 200},
            },
        )
    pump(rt, key, uid, lambda _: has_ready(rt))
    grant, wire, context = ready_wire(rt)
    feedback = context["feedback"][0]
    missing = [f"math.identity_{i}" for i in range(7, 10)]
    assert feedback["error"]["code"] == "draft_incomplete"
    assert feedback["error"]["context"]["missing_symbols"] == missing
    assert context["construction"]["missing_symbols"] == missing
    assert feedback["excerpt_truncated"] is True
    assert len(encode(feedback)) <= OUTPUT_LIMIT
    assert "not missing source evidence" in wire["instructions"]
    assert grant["provenance"]["prompt_version"].endswith(
        "/repair-feedback-1/construction-scope-1/input-domain-1/condition-coverage-3/helper-feasibility-1/task-cases-1"
    )
    assert rt.store.info(key)["revision_id"] == before
    reply(rt, partial(range(7, 10)))
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "accepted"
    assert ep["usage"]["calls"] == 3
    assert [item["status"] for item in ep["history"]] == ["partial", "partial", "complete"]


@pytest.mark.parametrize(
    "status,code",
    [
        ("needs_evidence", "needs_evidence"),
        ("needs_repair_context", "repair_context_requested"),
        ("needs_replanning", "representation_revision_requested"),
    ],
)
def test_explicit_provider_stop_kind_survives_interaction_without_keyword_guessing(rig, status, code):
    rt, gw = rig
    key, uid = preparation(rt, gw, mutate=many)
    before = rt.store.info(key)["revision_id"]
    pump(rt, key, uid, lambda _: has_ready(rt))
    # Same prose in both cases: classification must use the structured status.
    text = "Please supply diagnostic feedback from the source record."
    value = {"format": "adm-construction/1", "result": {"status": status, "summary": text}}
    reply(rt, value)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "stopped" and ep["reason"] == code
    assert ep["usage"]["calls"] == 1
    diag = ep["failure_diagnostics"]
    assert diag["code"] == code
    if code == "representation_revision_requested":
        assert diag["authority"] == "provider_report"
        assert diag["semantic_scope_verified"] is False
        assert diag["checked_error"] is None and diag["checked_error_authority"] is None
    assert (
        diag.get(
            "provider_reported",
            diag.get("provider_report", {}).get("authority") == "provider_report_not_verified",
        )
        is True
    )
    assert json.loads(ep["history"][-1]["diagnostic"]["output_excerpt"]) == value
    view = rt.interactions.get(key, uid)
    assert view["failure_code"] == code
    assert view["failure_diagnostics"]["items"][0]["diagnostic"] == diag
    assert rt.store.info(key)["revision_id"] == before
    for _ in range(3):
        rt.learning.tick()
    assert rt.learning.episode(key, ep["id"])["usage"]["calls"] == 1


def test_legacy_missing_repair_context_stops_before_dispatch(rig):
    rt, gw = rig
    key, uid = preparation(rt, gw, mutate=many)
    pump(rt, key, uid, lambda _: has_ready(rt))
    reply(rt, partial(range(4)))
    eid = task(rt, key, uid)["execution"]["steps"][0]["episode_id"]
    for _ in range(5):
        ep = rt.learning._get(key, eid)
        if ep["status"] == "queued":
            break
        rt.learning.tick()
    assert ep["status"] == "queued"
    ep["feedback"] = [{"omitted": True, "bytes": 18833, "digest": "legacy"}]
    with rt.store.db(key) as db:
        rt.learning._save(db, ep)
    before = rt.store.info(key)["revision_id"]
    rt.learning.tick()
    stopped = rt.learning.episode(key, eid)
    assert stopped["reason"] == "repair_context_unavailable"
    assert stopped["failure_diagnostics"]["provider_call_dispatched"] is False
    assert stopped["usage"]["calls"] == 1
    assert stopped["draft"] == ep["draft"]
    assert rt.store.info(key)["revision_id"] == before


@pytest.mark.parametrize("construction", [True, False])
def test_service_stop_schema_and_decoder_preserve_closed_core_grammar(construction):
    core = construction_format if construction else provider_format
    before = core.response_schema(DEFAULT_CONTRACT)
    schema = response_schema(DEFAULT_CONTRACT, construction=construction)
    assert core.response_schema(DEFAULT_CONTRACT) == before
    if construction:
        value = {
            "format": "adm-construction/1",
            "result": {"status": "needs_repair_context", "summary": "Missing receiver feedback"},
        }
        assert schema["properties"]["result"]["anyOf"][:-2] == before["properties"]["result"]["anyOf"]
    else:
        value = {
            "format": "adm-finite-proposal/2",
            "status": "needs_repair_context",
            "summary": "Missing receiver feedback",
            "declarations": [],
            "retractions": [],
        }
        expected = deepcopy(before)
        expected["properties"]["status"]["enum"].extend(["needs_repair_context", "needs_replanning"])
        from awm_adm.providers.representation_issue import schema as issue_schema

        expected["properties"]["representation_issue"] = issue_schema()
        expected["required"].append("representation_issue")
        assert schema == expected
    assert (
        decode(encode(value), Budget(), DEFAULT_CONTRACT, construction=construction)["status"]
        == "needs_repair_context"
    )
    malformed = deepcopy(value)
    (malformed["result"] if construction else malformed)["unexpected"] = True
    with pytest.raises(ADMError):
        decode(encode(malformed), Budget(), DEFAULT_CONTRACT, construction=construction)
    executable = deepcopy(value)
    (executable["result"] if construction else executable)["retractions"] = ["math.retained"]
    with pytest.raises(ADMError):
        decode(encode(executable), Budget(), DEFAULT_CONTRACT, construction=construction)
    ordinary = deepcopy(value)
    (ordinary["result"] if construction else ordinary)["status"] = "needs_evidence"
    assert (
        decode(encode(ordinary), Budget(), DEFAULT_CONTRACT, construction=construction)["status"]
        == "needs_evidence"
    )


def test_guidance_is_model_neutral_and_keeps_counterexample_authority():
    spec = specification({"task": {"acquisition_contract": DEFAULT_CONTRACT}, "feedback": []})
    assert "feedback.error" in spec["instructions"]
    assert "needs_repair_context" in spec["instructions"]
    assert "Never guess missing domain facts" in spec["instructions"]
