"""Measured initial repair shares, rather than refills, construction attempts."""

from copy import deepcopy

from awm_adm.runtime.protocol import dumps, loads

from .interaction_support import plan, reply, respond
from .ported.provider_fixtures import wire_expression
from .test_application import app_runtime as app_runtime
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_attempt_policy import ready_wire
from .test_learning_service import rig as rig


def test_initial_measured_repair_preserves_meaning_and_shared_budget(rig):
    rt, gw = rig
    text = "Retain every document regardless of the supplied numeric labels."

    def oversized(p):
        p["vocabulary"] = {}
        p["children"][0].update(
            objective=text,
            interfaces={
                "archive.retain": {
                    "kind": "function",
                    "params": {
                        "first": {"kind": "int", "min": 0, "max": 65535},
                        "second": {"kind": "int", "min": 0, "max": 65535},
                    },
                    "returns": {"kind": "bool"},
                }
            },
        )

    key, uid = preparation(rt, gw, mutate=oversized, text=text)
    t = task(rt, key, uid)
    before = rt.store.info(key)["revision_id"]
    assert t["execution_authorized"] is False and t["specification"] is None
    original = t["initial_representation_repair"]["original"]
    assert original["representation_assessment"]["status"] == "lower_bound_exceeds_budget"
    assert rt.conversations.teaching.tick()
    _, _, context = ready_wire(rt)
    assert (
        context["initial_representation_repair"]["checked_capacity"]["authority"] == "local_structural_check"
    )
    p = plan([i["id"] for i in t["inputs"]])
    p["vocabulary"] = {}
    p["children"][0].update(
        objective=text,
        interfaces={"archive.retain": {"kind": "function", "params": {}, "returns": {"kind": "bool"}}},
    )
    rows = deepcopy(original["condition_coverage"]["conditions"])
    respond(
        rt,
        {
            "status": "ready",
            "message": "Irrelevant labels need no enumeration",
            "plan_json": dumps(p).decode(),
            "condition_coverage": rows,
        },
    )
    t = task(rt, key, uid)
    assert t["specification"]["repair_policy"]["representation_repairs"] == 0
    pump(rt, key, uid, lambda _: has_ready(rt))
    ep = rt.learning.episode(key, task(rt, key, uid)["execution"]["steps"][0]["episode_id"])
    assert ep["body"]["limits"]["max_calls"] == 2
    assert rt.store.info(key)["revision_id"] == before
    reply(
        rt,
        {
            "format": "adm-construction/1",
            "result": {
                "status": "draft",
                "summary": "Constant retention",
                "definitions": {
                    "archive.retain": {"body": wire_expression({"op": "literal", "value": True})}
                },
                "declarations": [],
                "discard": [],
                "retractions": [],
            },
        },
    )
    final = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert final["execution"]["steps"][0]["status"] == "accepted"
    with rt.store.db() as db:
        grants = [loads(r[0]) for r in db.execute("SELECT body FROM grants")]
    assert sum(g.get("operation_id", "").endswith("-initial-representation-repair") for g in grants) == 1


def test_repair_cannot_drop_or_change_existing_cases():
    from awm_adm.teaching.initial_repair import retained_meaning

    interface = {"kind": "function", "params": {"enabled": {"kind": "bool"}}, "returns": {"kind": "bool"}}
    original = {
        "plan": {
            "requirements": None,
            "children": [
                {"kind": "capability", "input_ids": ["input"], "interfaces": {"policy.keep": interface}}
            ],
        },
        "contracts": [{"allowed_helpers": []}],
        "condition_coverage": {
            "conditions": [
                {
                    "symbol": "policy.keep",
                    "input_id": "input",
                    "material_id": None,
                    "source_quote": "Keep enabled entries",
                    "condition": "Enabled entries remain",
                    "cases": [
                        {"inputs_json": '{"enabled":true}', "result_json": "true"},
                        {"inputs_json": '{"enabled":false}', "result_json": "false"},
                    ],
                }
            ]
        },
    }
    revised = deepcopy(original)
    assert retained_meaning(original, revised)
    assert len(revised["initial_case_remappings"]["cases"]) == 2
    revised = deepcopy(original)
    revised["condition_coverage"]["conditions"][0]["cases"].pop()
    assert not retained_meaning(original, revised)
    revised = deepcopy(original)
    revised["condition_coverage"]["conditions"][0]["cases"][0]["result_json"] = "false"
    assert not retained_meaning(original, revised)
    revised = deepcopy(original)
    revised["condition_coverage"]["conditions"][0]["cases"][0]["inputs_json"] = '{ "enabled": true }'
    assert retained_meaning(original, revised)
