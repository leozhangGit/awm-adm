"""Exact finite validation, bounded type reuse and first-exhaustion reporting."""

import pytest

from awm_adm.engine import Budget, Instance, Model, build_candidate
from awm_adm.engine import types as ty
from awm_adm.engine.errors import ResourceLimit
from awm_adm.engine.expressions import Interpreter
from awm_adm.engine.model import admit
from awm_adm.learning.diagnostics import admission_capacity
from awm_adm.teaching.compute import Headers
from awm_adm.teaching.diagnostics import PreparationError
from awm_adm.teaching.feasibility import LEGACY_PROFILE, PROFILE, Counter, check

from .interaction_support import definition, reply
from .test_application import app_runtime as app_runtime
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_service import rig as rig
from .test_preparation_feasibility import finite, function, planned


def document(size=1000):
    return {
        "profile": "finite-v0",
        "declarations": {"sample.check": {**function(size), "body": {"op": "literal", "value": True}}},
    }


@pytest.mark.parametrize(
    "work,elapsed,expected", [(1, 0, ["work"]), (100, 2, ["time"]), (1, 2, ["work", "time"])]
)
def test_budget_reports_exact_exhausted_dimensions(work, elapsed, expected):
    b = Budget(work, 1)
    b._started -= elapsed
    with pytest.raises(ResourceLimit) as caught:
        b.tick(2)
    d = caught.value.context
    assert d["exhausted"] == expected
    assert d["work"] == 2 and d["work_limit"] == work and d["time_limit_ms"] == 1000


def test_first_exhaustion_survives_receipt_and_preserves_model():
    owner = Instance()
    before = owner.info()
    owner.receive(
        build_candidate(
            Model.empty(),
            document()["declarations"],
            candidate_id="bounded",
            evidence=[
                {
                    "artifact_kind": "evidence",
                    "evidence_kind": "synthetic_fixture",
                    "origin": "offline",
                    "scope": "Capacity diagnostics",
                    "content": "Synthetic observed behavior",
                }
            ],
        ),
        review_required=False,
    )
    result = owner.decide_next(budget=Budget(1000, 10))
    assert result["status"] == "inconclusive"
    report = result["decision"]["report"]["admission"]
    assert report["symbol"] == "sample.check" and report["phase"] == "exhaustive_validation"
    assert report["symbol_inputs_completed"] > 0
    d = admission_capacity(result["decision"]["report"])
    assert d["budget"]["work"] == 1001 and d["budget"]["work_limit"] == 1000
    assert d["budget"]["exhausted"] == ["work"] and d["provider_report"] is None
    assert owner.info()["theory_version"] == before["theory_version"]
    assert owner.info()["support_root"] == before["support_root"]


@pytest.mark.parametrize(
    "spec",
    [
        {"kind": "bool"},
        finite(3),
        {"kind": "enum", "values": ["a", "b"]},
        {"kind": "record", "fields": {"x": finite(2), "y": {"kind": "bool"}}},
        {"kind": "sum", "variants": {"empty": {"kind": "record", "fields": {}}, "n": finite(3)}},
        {"kind": "vector", "element": {"kind": "bool"}, "length": 0},
        {"kind": "vector", "element": {"kind": "record", "fields": {"flag": {"kind": "bool"}}}, "length": 2},
    ],
)
def test_membership_lower_bound_matches_actual_unchanged_checker(spec):
    t = ty.parse(spec, lambda _: None)
    expected, exact = Counter(Budget()).membership(t)
    b = Budget()
    for value in ty.members(t, Budget(), None):
        assert ty.contains(t, value, b, None)
    assert exact and b.used == expected
    plan = planned({"sample.check": {"kind": "function", "params": {"x": spec}, "returns": {"kind": "bool"}}})
    budget = Budget()
    result = check(plan, Headers(Model.empty(), plan["children"][0]["interfaces"], budget), budget)
    candidate = {
        "profile": "finite-v0",
        "declarations": {
            "sample.check": {
                **plan["children"][0]["interfaces"]["sample.check"],
                "body": {"op": "literal", "value": True},
            }
        },
    }
    accepted = admit(candidate)
    assert accepted.status == "accepted"
    assert result["validation_work_lower_bound"] <= accepted.report["work"]


def test_input_type_cost_stops_a_domain_that_assignment_count_alone_allows():
    p = planned({"sample.check": function(100, 100)})
    for profile, should_fail in [(LEGACY_PROFILE, False), (PROFILE, True)]:
        b = Budget(20000, 10)
        view = Headers(Model.empty(), p["children"][0]["interfaces"], b)
        if should_fail:
            with pytest.raises(PreparationError) as caught:
                check(p, view, b, profile=profile)
            d = caught.value.diagnostic["checked_capacity"]
            assert d["validation_work_lower_bound"] == 40000
            assert d["input_assignments_lower_bound"] == 10000
        else:
            assert check(p, view, b, profile=profile)["status"] == "lower_bound_within_budget"


def tagged_document():
    result = document(80)
    t = {"kind": "sum", "variants": {"some": finite(100)}}
    result["declarations"]["sample.check"].update(
        returns=t, body={"op": "tag", "type": t, "tag": "some", "value": {"op": "var", "name": "p0"}}
    )
    return result


def test_type_reuse_preserves_checks_hashes_results_and_rejections(monkeypatch):
    cached = admit(tagged_document())
    assert cached.status == "accepted", cached.report
    assert cached.model._interpreter._type_cache[1]
    monkeypatch.setattr(Interpreter, "_seal_types", lambda self: None)
    uncached = admit(tagged_document())
    assert uncached.status == "accepted"
    assert cached.model.version == uncached.model.version
    assert cached.model.index == uncached.model.index and cached.report["checks"] == uncached.report["checks"]
    assert cached.report["work"] < uncached.report["work"]
    for value in range(80):
        assert (
            cached.model.call("sample.check", {"p0": value})["value"]
            == uncached.model.call("sample.check", {"p0": value})["value"]
        )
    invalid = tagged_document()
    invalid["declarations"]["sample.check"]["returns"]["variants"]["some"]["max"] = 10
    uncache_bad = admit(invalid)
    monkeypatch.undo()
    cache_bad = admit(invalid)
    assert cache_bad.status == uncache_bad.status == "rejected"
    assert cache_bad.report["error"] == uncache_bad.report["error"]
    assert admit(tagged_document(), budget=Budget(200, 10)).status == "inconclusive"


def test_type_reuse_is_bounded_and_never_trusts_mutable_caller_specs():
    from awm_adm.engine.data import freeze

    e = Interpreter({}, {})
    e._seal_types()
    for i in range(1030):
        e.type(freeze(finite(i + 1)), Budget())
    assert len(e._type_cache[1]) == 1024
    assert e._type_cache_work <= 8192
    source = finite(2)
    assert e.type(source, Budget()).parts == (0, 1)
    source["max"] = 4
    assert e.type(source, Budget()).parts == (0, 4)
    # A different model/type table cannot reuse the old parsed references.
    e.types = {"sample.Type": ty.BOOL}
    ref = freeze({"ref": "sample.Type"})
    assert e.type(ref, Budget()) == ty.BOOL
    e.types = {"sample.Type": ty.Type("int", (0, 3))}
    assert e.type(ref, Budget()).kind == "int"


def test_admission_exhaustion_reaches_episode_interaction_and_keeps_observation(rig, monkeypatch):
    rt, gw = rig
    intent = {"role": "observation", "basis": "Synthetic inspected behavior"}
    key, uid = preparation(rt, gw, knowledge_intent=intent)
    pump(rt, key, uid, lambda _: has_ready(rt))
    before = rt.store.info(key)
    original = rt.learning._compute

    def bounded(key, ep, operation, *args, **kwargs):
        if operation != "learning_admit":
            return original(key, ep, operation, *args, **kwargs)
        # Authored offline fault injection at the real admission boundary.
        local = admit(document(), budget=Budget(1000, 10))
        return {
            "status": "inconclusive",
            "decision": {"mode": "backward", "report": {"admission": local.report}},
            "work": 1001,
        }

    monkeypatch.setattr(rt.learning, "_compute", bounded)
    reply(rt, definition())
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "rejected" and ep["reason"] == "inconclusive"
    assert ep["failure_diagnostics"]["symbol"] == "sample.check"
    view = rt.interactions.get(key, uid)
    assert view["failure_code"] == "resource_exhausted"
    assert view["teaching"]["admissions"][0]["classification"] == "unresolved"
    assert view["teaching"]["admissions"][0]["diagnostic"]["phase"] == "exhaustive_validation"
    assert view["failure_diagnostics"]["items"][0]["diagnostic"]["budget"]["work_limit"] == 1000
    assert rt.store.info(key)["revision_id"] == before["revision_id"]
    assert task(rt, key, uid)["inputs"][0]["knowledge_intent"] == intent
    assert ep["usage"]["calls"] == 1  # No second construction attempt.
    assert len(ep["receipts"]) == 1 and ep["receipts"][0]["status"] == "inconclusive"
    assert ep["failure_diagnostics"]["provider_report"] is None


def test_artifact_capacity_reports_the_actual_artifact_not_last_checked_function():
    from awm_adm.engine.artifacts import MemoryStore

    class FullStore(MemoryStore):
        def put(self, raw):
            raise ResourceLimit("Artifact storage is full")

    candidate = document(2)
    candidate["declarations"]["sample.later"] = {**function(2), "body": {"op": "literal", "value": True}}
    result = admit(candidate, store=FullStore())
    assert result.status == "inconclusive"
    assert result.report["phase"] == "artifacts"
    assert result.report["symbol"] == "sample.check"
    assert result.report["symbol_inputs_completed"] is None
    diagnostic = admission_capacity(result.report)
    assert diagnostic["scope"] == "local_capacity" and diagnostic["budget"] == {}
    assert "computation budget" not in diagnostic["message"]
