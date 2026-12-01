"""Independent example oracles and the real durable learning/publication path."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, admit
from awm_adm.engine.errors import InvalidIR
from awm_adm.runtime.protocol import dumps, loads
from awm_adm.teaching.cases import capture, execute

from .interaction_support import plan, reply, respond
from .ported.provider_fixtures import wire_expression
from .test_application import app_runtime as app_runtime
from .test_direct_ask import recorded, work
from .test_direct_teach import has_ready, pump, task
from .test_learning_attempt_policy import ready_wire
from .test_learning_service import rig as rig
from .test_representation_repair import BOOL, checked, mapping


def model(body):
    return admit(
        {
            "profile": "finite-v0",
            "declarations": {
                "policy.result": {
                    "kind": "function",
                    "params": {"selected": BOOL},
                    "returns": BOOL,
                    "body": body,
                }
            },
        }
    ).model


@pytest.mark.parametrize("value", [False, True])
def test_constant_substitution_fails_real_interpreter_examples(value):
    coverage = checked([mapping()])
    r = execute(model({"op": "literal", "value": value}), capture(coverage), coverage, {}, Budget())
    assert r["status"] == "mismatch" and not r["semantic_scope_verified"]


def test_suite_immutable_and_budget_is_not_a_pass():
    coverage = checked([mapping()])
    suite = capture(coverage)
    m = model({"op": "var", "name": "selected"})
    assert execute(m, suite, coverage, {}, Budget())["status"] == "passed"
    exhausted = execute(m, suite, coverage, {}, Budget(1, 1))
    assert exhausted["status"] == "inconclusive" and not exhausted["complete"]
    assert exhausted["error"]["code"] == "resource_exhausted"
    bad = deepcopy(suite)
    bad["cases"] = []
    with pytest.raises(InvalidIR):
        execute(m, bad, coverage, {}, Budget())


@pytest.mark.parametrize("field", ["inputs", "expected"])
def test_suite_verification_distinguishes_boolean_from_integer(field):
    from awm_adm.teaching.cases import verify

    coverage = checked([mapping()])
    suite = capture(coverage)
    if field == "inputs":
        suite["cases"][0]["inputs"]["selected"] = 0
    else:
        suite["cases"][0]["expected"] = 0
    with pytest.raises(InvalidIR, match="captured condition coverage"):
        verify(suite, coverage)


def test_durable_workflow_repairs_wrong_body_without_publishing_it(rig):
    rt, gw = rig
    key = rt.create("Example gate")["id"]
    recorded(rt, gw, {})
    item = rt.interactions.submit(key, "teach", {"text": "Preserve unselected items."})
    uid = item["id"]
    assert rt.conversations.teaching.tick()
    turn = work(rt, key, uid)["turn_id"]
    p = plan([turn])
    p["vocabulary"] = {}
    p["children"][0].update(
        objective="Preserve unselected items.",
        interfaces={"policy.result": {"kind": "function", "params": {"selected": BOOL}, "returns": BOOL}},
    )
    respond(
        rt,
        {
            "status": "ready",
            "message": "Prepared",
            "plan_json": dumps(p).decode(),
            "condition_coverage": [mapping(input_id=turn)],
        },
    )
    before = rt.store.info(key)["revision_id"]
    for body, expected in [
        ({"op": "literal", "value": True}, "invalid"),
        ({"op": "var", "name": "selected"}, "accepted"),
    ]:
        pump(rt, key, uid, lambda _: has_ready(rt))
        if expected == "accepted":
            assert rt.store.info(key)["revision_id"] == before
            _, _, context = ready_wire(rt)
            assert context["feedback"][0]["error"]["code"] == "task_case_mismatch"
        reply(
            rt,
            {
                "format": "adm-construction/1",
                "result": {
                    "status": "draft",
                    "summary": "Candidate",
                    "definitions": {"policy.result": {"body": wire_expression(body)}},
                    "declarations": [],
                    "discard": [],
                    "retractions": [],
                },
            },
        )
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    ep = rt.learning.episode(key, done["execution"]["steps"][0]["episode_id"])
    assert ep["status"] == "accepted" and ep["usage"]["calls"] == 2
    with rt.store.db(key) as db:
        rows = db.execute("SELECT status,data FROM learning_receipts ORDER BY seq").fetchall()
    assert [r[0] for r in rows] == ["invalid", "accepted"]
    assert loads(rows[0][1])["accepted_revision"] is None
    assert loads(rows[1][1])["task_case_check"]["status"] == "passed"
    from .test_application import client

    with client(rt) as http:
        response = http.get(f"/api/v1/adms/{key}/interactions/{uid}")
        assert response.status_code == 200
        summary = response.json()["workflow_outcome"]
        assert summary["publication_count"] == 1
        assert summary["dispatch"]["unknown"] == 0
        assert summary["objectives"]["accepted"] == 1
        same = http.get(f"/api/v1/adms/{key}/interactions/{uid}").json()
        assert same["workflow_outcome"] == summary
        page = http.get(f"/api/v1/adms/{key}/knowledge?query=unselected").json()
        assert any(r.get("capability", {}).get("status") == "available" for r in page["items"])
    assert task(rt, key, uid)["specification"]["requirements_authority"] == "uninstalled_proposal"


def test_independent_fixture_families_and_legitimate_constants():
    from awm_adm.teaching.cases import PROFILE

    families = [
        (
            "allocation.permitted",
            {"n": {"kind": "int", "min": 0, "max": 3}},
            {"kind": "bool"},
            {"op": "le", "args": [{"op": "var", "name": "n"}, {"op": "literal", "value": 2}]},
            [({"n": 2}, True), ({"n": 3}, False)],
        ),
        (
            "transform.increment",
            {"n": {"kind": "int", "min": 0, "max": 2}},
            {"kind": "int", "min": 1, "max": 3},
            {"op": "add", "args": [{"op": "var", "name": "n"}, {"op": "literal", "value": 1}]},
            [({"n": 0}, 1), ({"n": 2}, 3)],
        ),
        (
            "observation.unit",
            {},
            {"kind": "enum", "values": ["degrees", "metres"]},
            {"op": "literal", "type": {"kind": "enum", "values": ["degrees", "metres"]}, "value": "degrees"},
            [({}, "degrees")],
        ),
    ]
    for symbol, params, output, body, expected in families:
        coverage = {
            "conditions": [
                {
                    "symbol": symbol,
                    "cases": [
                        {"inputs_json": dumps(a).decode(), "result_json": dumps(b).decode()}
                        for a, b in expected
                    ],
                }
            ]
        }
        suite = capture(coverage)
        assert suite["profile"] == PROFILE
        m = admit(
            {
                "profile": "finite-v0",
                "declarations": {
                    symbol: {"kind": "function", "params": params, "returns": output, "body": body}
                },
            }
        ).model
        assert execute(m, suite, coverage, {}, Budget())["status"] == "passed"
