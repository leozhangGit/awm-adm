"""Captured attempt policy, progressive construction and precise exhaustion; offline only."""

import base64
import json

import pytest

from awm_adm.llm_limits import aggregate, teaching_calls, teaching_max_calls
from awm_adm.runtime.protocol import RuntimeFault, dumps, loads
from awm_adm.runtime.service import Runtime

from .interaction_support import definition, reply
from .test_application import app_runtime as app_runtime
from .test_application import configuration
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_service import connection, episode
from .test_learning_service import rig as rig
from .test_service_settings import change


def many(plan):
    child = plan["children"][0]
    child["objective"] = "Construct ten independent bounded identity functions."
    child["interfaces"] = {
        f"math.identity_{i}": {
            "kind": "function",
            "params": {"n": {"kind": "int", "min": 0, "max": 5}},
            "returns": {"kind": "int", "min": 0, "max": 5},
        }
        for i in range(10)
    }
    plan["vocabulary"] = {"aliases": {f"identity {i}": [f"math.identity_{i}"] for i in range(10)}}


def partial(indices):
    value = definition()
    value["result"]["definitions"] = {
        f"math.identity_{i}": {"body": {"op": "var", "name": "n"}} if i in indices else None
        for i in range(10)
    }
    return value


def ready_wire(rt):
    with rt.store.db() as db:
        grant = loads(db.execute("SELECT body FROM grants WHERE status='ready'").fetchone()[0])
    wire = json.loads(base64.b64decode(grant["wire"]))
    return grant, wire, json.loads(wire["input"][0]["content"])


def test_three_progressive_attempts_complete_ten_definitions_and_preserve_validation(rig):
    rt, gw = rig
    key, uid = preparation(rt, gw, mutate=many)
    run = task(rt, key, uid)["execution"]
    assert run["llm_limits"]["aggregate"] == aggregate(run["llm_limits"]["call"], 5)
    assert task(rt, key, uid)["specification"]["repair_policy"]["max_attempts"] == 3
    base = rt.store.info(key)["revision_id"]
    for index, (indices, remaining) in enumerate([(range(3), 10), (range(3, 5), 7), (range(5, 10), 5)]):
        pump(rt, key, uid, lambda _: has_ready(rt))
        grant, wire, context = ready_wire(rt)
        assert context["learning_budget"] == {
            "calls_used": index,
            "calls_limit": 3,
            "calls_remaining_including_this": 3 - index,
            "required_definitions": 10,
            "constructed_definitions": 10 - remaining,
            "missing_definitions": remaining,
        }, context.get("feedback")
        assert "do not deliberately" in wire["instructions"]
        assert "Never fill gaps with guessed" in wire["instructions"]
        assert grant["provenance"]["prompt_version"].endswith(
            "/attempt-budget-1/repair-feedback-1/construction-scope-1/input-domain-1/condition-coverage-3/helper-feasibility-1/task-cases-1"
        )
        assert rt.store.info(key)["revision_id"] == base
        reply(rt, partial(indices))
    current = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, current["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "accepted"
    assert ep["usage"]["calls"] == 3
    assert len(ep["history"]) == 3
    for i in (0, 9):
        value = rt.query(
            key,
            {
                "op": "evaluate",
                "module": "math",
                "expression": {
                    "op": "call",
                    "function": f"math.identity_{i}",
                    "args": {"n": {"op": "literal", "value": 4}},
                },
            },
        )
        assert value["result"]["value"] == 4


def test_exhaustion_reports_calls_and_missing_definitions_without_publication(rig):
    rt, gw = rig
    change(rt, learning_attempts=2)
    key, uid = preparation(rt, gw, mutate=many)
    base = rt.store.info(key)["revision_id"]
    for indices in (range(3), range(3, 5)):
        pump(rt, key, uid, lambda _: has_ready(rt))
        reply(rt, partial(indices))
    current = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    step = current["execution"]["steps"][0]
    assert step["status"] == "unresolved"
    assert step["reason"] == "learning_call_limit_reached"
    diag = step["failure_diagnostics"]
    assert (diag["used"], diag["limit"], diag["missing_definitions"], diag["required_definitions"]) == (
        2,
        2,
        5,
        10,
    )
    assert diag["provider_call_dispatched"] is False
    assert "2 of 2 calls" in diag["message"] and "5 of 10" in diag["message"]
    view = rt.interactions.get(key, uid)
    assert view["failure_code"] == "learning_call_limit_reached"
    assert view["failure_diagnostics"]["items"][0]["diagnostic"] == diag
    assert current["execution"]["summary"]["unresolved"][0]["diagnostic"] == diag
    assert rt.store.info(key)["revision_id"] == base
    ep = rt.learning.episode(key, step["episode_id"])
    assert ep["no_progress"] == 0
    assert ep["usage"]["calls"] == 2
    assert [r["status"] for r in ep["receipts"]] == ["partial", "partial"]


def test_settings_capture_omission_replay_and_restart(tmp_path):
    cfg = configuration(tmp_path / "attempts")
    rt = Runtime(cfg, start_scheduler=False)
    try:
        assert rt.settings.get()["values"]["learning_attempts"] == cfg.learning.episode.max_calls
        state = change(rt, learning_attempts=8)
        assert rt.settings.episode.max_calls == 8
        legacy = dict(state["values"])
        legacy.pop("learning_attempts")
        rt.settings.update({"expected_revision": state["revision"], "values": legacy})
        assert rt.settings.get()["values"]["learning_attempts"] == 8
        before = rt.settings.get()
        with pytest.raises(RuntimeFault, match="at most 39"):
            change(rt, learning_attempts=40)
        assert rt.settings.get() == before
        change(rt, learning_attempts=1)
        assert rt.settings.episode.no_progress_attempts == 1
    finally:
        rt.close()
    rt = Runtime(cfg, start_scheduler=False)
    try:
        assert rt.settings.get()["values"]["learning_attempts"] == 1
    finally:
        rt.close()


def test_new_teach_and_direct_episode_share_policy_and_old_work_keeps_limits(rig):
    rt, gw = rig
    conn = connection(rt, gw)
    key = rt.create("Captured learning policy")["id"]
    change(rt, learning_attempts=8)
    direct = episode(rt, key, conn)
    assert direct["body"]["limits"]["max_calls"] == 8
    rt.learning.cancel(key, direct["id"])
    key, uid = preparation(rt, gw, key=key)
    before = task(rt, key, uid)
    assert before["execution"]["llm_limits"]["aggregate"]["max_calls"] == 10
    change(rt, learning_attempts=1)
    assert task(rt, key, uid) == before
    assert rt.learning.episode(key, direct["id"])["body"]["limits"]["max_calls"] == 8
    pump(rt, key, uid, lambda _: has_ready(rt))
    step = task(rt, key, uid)["execution"]["steps"][0]
    assert rt.learning.episode(key, step["episode_id"])["body"]["limits"]["max_calls"] == 8


def test_retained_teach_without_attempt_capture_keeps_two_call_envelope(rig):
    rt, gw = rig
    # Simulate an existing task captured before the additive policy field.
    key, uid = preparation(rt, gw)
    t = task(rt, key, uid)
    t["llm_limits"].pop("learning_attempts")
    t["execution"]["llm_limits"].pop("learning_attempts")
    t["execution"]["llm_limits"]["aggregate"] = aggregate(t["llm_limits"]["call"], 4)
    with rt.store.db(key) as db:
        db.execute("UPDATE teaching_tasks SET body=? WHERE id=?", (dumps(t), uid))
    change(rt, learning_attempts=8)
    pump(rt, key, uid, lambda _: has_ready(rt))
    step = task(rt, key, uid)["execution"]["steps"][0]
    ep = rt.learning.episode(key, step["episode_id"])
    assert ep["body"]["limits"]["max_calls"] == 2
    assert task(rt, key, uid)["execution"]["llm_limits"]["aggregate"]["max_calls"] == 4


def test_no_progress_still_stops_before_larger_call_ceiling(rig):
    rt, gw = rig
    change(rt, learning_attempts=8)
    key, uid = preparation(rt, gw, mutate=many)
    for _ in range(3):
        pump(rt, key, uid, lambda _: has_ready(rt))
        reply(rt, partial([]))
    current = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, current["execution"]["steps"][0]["episode_id"])
    assert ep["reason"] == "no_progress"
    assert ep["no_progress"] == 2
    assert ep["usage"]["calls"] == 3
    assert all(r["status"] != "accepted" for r in ep["receipts"])


def test_mixed_plan_and_maximum_envelope_use_same_attempt_policy():
    children = [{"kind": "capability"}, {"kind": "facts", "material": {}}, {"kind": "reaffirmation"}]
    children[1]["material"] = {"selected": True}
    assert teaching_calls(children, 8) == 2 + 8 + 6
    assert teaching_max_calls(4, 8) == 34
    assert teaching_calls(children) == 2 + 2 + 6


def test_token_exhaustion_diagnostic_preserves_resource_and_progress():
    from awm_adm.engine.acquisition import DEFAULT_CONTRACT
    from awm_adm.learning.diagnostics import EpisodeCapacityExceeded, check_episode_capacity

    ep = {
        "body": {
            "limits": {"max_calls": 8, "max_input_tokens": 1000, "max_output_tokens": 1000},
            "task": {
                "acquisition_contract": {**DEFAULT_CONTRACT, "required_symbols": ["other.a", "other.b"]}
            },
        },
        "draft": {"declarations": {"other.a": {}}},
    }
    usage = {"calls": 1, "input_tokens": 700, "output_tokens": 100}
    with pytest.raises(EpisodeCapacityExceeded) as failure:
        check_episode_capacity(ep, usage, {"calls": 1, "input_tokens": 301, "output_tokens": 10})
    diag = failure.value.diagnostic
    assert diag["code"] == "learning_token_limit_reached"
    assert (diag["resource"], diag["used"], diag["limit"], diag["available"]) == (
        "input_tokens",
        700,
        1000,
        300,
    )
    assert diag["missing_definitions"] == 1
    assert diag["provider_call_dispatched"] is False


def test_settings_learning_attempts_public_api_and_atomic_invalid_edits(app_runtime):
    from .test_application import client

    api = client(app_runtime)
    before = api.get("/api/v1/settings").json()
    values = before["values"] | {"learning_attempts": 8}
    saved = api.put("/api/v1/settings", json={"expected_revision": before["revision"], "values": values})
    assert saved.status_code == 200
    assert saved.json()["values"]["learning_attempts"] == 8
    for attempts in (0, True, 1.5, 101, 40):
        result = api.put(
            "/api/v1/settings",
            json={
                "expected_revision": saved.json()["revision"],
                "values": values | {"learning_attempts": attempts},
            },
        )
        assert result.status_code == 422
        assert api.get("/api/v1/settings").json() == saved.json()


def test_exploratory_default_contract_progress_is_not_an_invented_completeness_claim():
    from awm_adm.learning.diagnostics import EpisodeCapacityExceeded, learning_progress

    ep = {"body": {"task": {"acquisition_contract": None}, "limits": {"max_calls": 1}}, "draft": None}
    assert learning_progress(ep) == {
        "required_definitions": 0,
        "constructed_definitions": 0,
        "missing_definitions": 0,
    }
    failure = EpisodeCapacityExceeded(ep, {"calls": 1}, "calls", 1)
    assert "no complete candidate passed admission" in failure.diagnostic["message"]
