"""Condition handoff and bounded new-contract repair; synthetic providers only."""

from copy import deepcopy

import pytest

from awm_adm.engine import Budget, Model
from awm_adm.runtime.protocol import RuntimeFault, dumps, loads
from awm_adm.teaching.compute import Headers
from awm_adm.teaching.coverage import check
from awm_adm.teaching.diagnostics import PreparationError

from .interaction_support import plan, reply, respond
from .ported.provider_fixtures import wire_expression
from .test_application import app_runtime as app_runtime
from .test_condition_coverage import stopped
from .test_direct_teach import has_ready, preparation, pump, task
from .test_learning_attempt_policy import ready_wire
from .test_learning_service import rig as rig
from .test_service_settings import change
from .test_teaching_revision import query, setup

BOOL = {"kind": "bool"}


def mapping(symbol="policy.result", input_id="turn"):
    return {
        "symbol": symbol,
        "input_id": input_id,
        "material_id": None,
        "source_quote": "Preserve unselected items.",
        "condition": "Only selection permits a change",
        "mapping": "input",
        "input_paths": ["selected"],
        "dependencies": [],
        "result_meaning": "Whether to change",
        "cases": [
            {"inputs_json": '{"selected":false}', "result_json": "false"},
            {"inputs_json": '{"selected":true}', "result_json": "true"},
        ],
    }


def checked(rows):
    budget = Budget()
    p = plan(["turn"])
    p["children"][0]["interfaces"] = {
        "policy.result": {"kind": "function", "params": {"selected": BOOL}, "returns": BOOL}
    }
    view = Headers(Model.empty(), p["children"][0]["interfaces"], budget)
    return check(rows, p, [{"id": "turn", "text": "Preserve unselected items."}], view, Model.empty(), budget)


@pytest.mark.parametrize(
    "defect,code",
    [
        ("quote", "source_quote_mismatch"),
        ("path", "unknown_input_path"),
        ("dependency", "unknown_dependency"),
        ("missing", "missing_interface_coverage"),
        ("collision", "indistinguishable_cases"),
        ("duplicate", "missing_contrast_cases"),
    ],
)
def test_coverage_rejects_missing_or_inconsistent_mappings(defect, code):
    row = mapping()
    rows = [row]
    if defect == "quote":
        row["source_quote"] = "Invented"
    if defect == "path":
        row["input_paths"] = ["absent"]
    if defect == "dependency":
        row["dependencies"] = ["absent.definition"]
    if defect == "missing":
        rows = []
    if defect == "collision":
        row["cases"][1]["inputs_json"] = '{"selected":false}'
    if defect == "duplicate":
        row["cases"][1] = deepcopy(row["cases"][0])
    with pytest.raises(PreparationError) as err:
        checked(rows)
    assert err.value.diagnostic["code"] == code


def test_checked_mapping_is_not_semantic_assurance_or_owner_policy():
    result = checked([mapping()])
    assert result["semantic_scope_verified"] is False
    assert result["authority"] == "provider_proposed"
    conditional = mapping()
    conditional.update(
        mapping="conditional_result",
        input_paths=[],
        cases=[],
        result_meaning="Change if selected; otherwise preserve. No claim that selection holds.",
    )
    assert checked([conditional])["conditions"][0] == conditional


def start_repair(rt, gw, *, role="observation", attempts=4, mixed=False):
    change(rt, learning_attempts=attempts)
    key, _ = setup(rt)

    def narrow(p):
        p["children"][0].update(
            objective="Preserve unselected items.",
            interfaces={"policy.result": {"kind": "function", "params": {}, "returns": BOOL}},
        )
        p["vocabulary"] = {}
        if mixed:
            p["kind"] = "mixed"
            p["children"].insert(
                0,
                {
                    "kind": "reaffirmation",
                    "objective": "Retain the accepted ceiling unchanged",
                    "input_ids": p["children"][0]["input_ids"],
                    "interfaces": {},
                    "material": None,
                    "reuse_symbols": ["quota.ceiling"],
                },
            )

    key, uid = preparation(
        rt,
        gw,
        key,
        mutate=narrow,
        text="Preserve unselected items.",
        knowledge_intent={"role": role, "basis": "Synthetic bounded source claim"},
    )
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    prior = deepcopy(task(rt, key, uid)["specification"])
    stop = stopped(True)
    stop["result"]["representation_issue"]["input_id"] = context["task"]["owner_inputs"][0]["id"]
    reply(rt, stop)
    pump(rt, key, uid, lambda _: has_ready(rt))
    return key, uid, prior


def send_repair(rt, key, uid, *, different_symbol=False, component=None):
    t = task(rt, key, uid)
    p = plan([i["id"] for i in t["inputs"]])
    p["vocabulary"] = {}
    p["children"][0].update(
        objective="Preserve unselected items.",
        interfaces={
            "policy.other" if different_symbol else "policy.result": {
                "kind": "function",
                "params": {"selected": BOOL},
                "returns": BOOL,
            }
        },
    )
    rows = deepcopy(t["specification"]["condition_coverage"]["conditions"])
    if not different_symbol:
        rows.append(mapping(input_id=t["inputs"][0]["id"]))
    if component:
        p["children"][0]["interfaces"][component] = {
            "kind": "function",
            "params": {"selected": BOOL},
            "returns": BOOL,
        }
        rows.append(mapping(symbol=component, input_id=t["inputs"][0]["id"]))
    respond(
        rt,
        {
            "status": "ready",
            "message": "Condition represented.",
            "plan_json": dumps(p).decode(),
            **({"condition_coverage": rows} if not different_symbol else {}),
        },
    )


@pytest.mark.parametrize("role", ["observation", "adopted_rule"])
def test_repair_preserves_prior_model_intent_contracts_and_total_attempts(rig, role):
    rt, gw = rig
    key, uid, prior = start_repair(rt, gw, role=role)
    before = rt.store.info(key)["revision_id"]
    t = task(rt, key, uid)
    step = t["execution"]["steps"][0]
    old_id = step["episode_id"]
    old_body = deepcopy(rt.learning.episode(key, old_id)["body"])
    send_repair(rt, key, uid)
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    assert context["task"]["owner_inputs"][0]["knowledge_intent"]["role"] == role
    assert context["task"]["condition_coverage"]["semantic_scope_verified"] is False
    t = task(rt, key, uid)
    step = t["execution"]["steps"][0]
    ep = rt.learning.episode(key, step["episode_id"])
    assert ep["id"] != old_id and ep["body"]["limits"]["max_calls"] == 2
    assert step["representation_repair"]["remaining_construction_calls"] == 2
    assert t["specification"] == prior and rt.store.info(key)["revision_id"] == before
    assert rt.learning.episode(key, old_id)["body"] == old_body
    reply(
        rt,
        {
            "format": "adm-construction/1",
            "result": {
                "status": "draft",
                "summary": "Selected case",
                "definitions": {
                    "policy.result": {"body": wire_expression({"op": "var", "name": "selected"})}
                },
                "declarations": [],
                "discard": [],
                "retractions": [],
            },
        },
    )
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert done["execution"]["steps"][0]["status"] == "accepted"
    assert query(rt, key, "quota.ceiling")["value"] == 2
    with rt.store.db() as db:
        grants = [loads(r[0]) for r in db.execute("SELECT body FROM grants")]
    assert sum(g.get("representation_repair") is True for g in grants) == 1
    history = rt.interactions.get(key, uid)["teaching"]["steps"][0]["repair_history"]
    assert history["calls"]["accounted_total"] == 3
    assert history["calls"]["objective_limit"] == 4
    assert history["subsequent_episode"]["status"] == "accepted"
    assert history["stop_reason"] is None
    assert history["interface_changes"]["items"] == [
        {"symbol": "policy.result", "changed_fields": ["params"]}
    ]


@pytest.mark.parametrize("failure", ["scope", "unknown", "lost_ack", "cancel"])
def test_repair_failure_is_terminal_preserves_state_and_never_redispatches(rig, failure):
    rt, gw = rig
    key, uid, _ = start_repair(rt, gw)
    before = rt.store.info(key)["revision_id"]
    if failure == "scope":
        send_repair(rt, key, uid, different_symbol=True)
    elif failure == "unknown":
        job = rt.learning.claim()
        rt.learning.authorize(job["grant_id"], job["lease"])
        rt.learning.outcome(job["grant_id"], job["lease"], {"status": "outcome_unknown", "error": "timeout"})
    elif failure == "lost_ack":
        t = task(rt, key, uid)
        t["execution"]["steps"][0]["representation_repair"].pop("grant_id")
        with rt.store.db(key) as db:
            rt.conversations.teaching.save(db, t)
    else:
        rt.interactions.cancel(key, uid, "local_test")
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration" or t["status"] == "cancelled")
    assert rt.store.info(key)["revision_id"] == before
    assert done["execution"]["steps"][0]["status"] == "unresolved"
    for _ in range(4):
        rt.conversations.teaching.execution.tick()
    with rt.store.db() as db:
        rows = [loads(r[0]) for r in db.execute("SELECT body FROM grants")]
    assert sum(r.get("representation_repair") is True for r in rows) == 1


def test_typed_case_and_cross_entry_collision_are_rejected():
    row = mapping()
    row["cases"][0]["result_json"] = "7"
    with pytest.raises(PreparationError) as err:
        checked([row])
    assert err.value.diagnostic["code"] == "case_type_mismatch"
    first, second = mapping(), mapping()
    second["cases"][0]["result_json"] = "true"
    with pytest.raises(PreparationError) as err:
        checked([first, second])
    assert err.value.diagnostic["code"] == "indistinguishable_cases"


def test_declared_dependency_closure_is_disclosed_without_unrelated_bodies():
    from awm_adm.learning.preservation import selected_model

    from .test_teaching_revision import instance

    model = instance().model
    contract = {"required_symbols": ["new.rule"], "interfaces": {}}
    selected, coverage = selected_model(model, contract, Budget(), dependencies=["quota.permits"])
    assert "quota.permits" in selected["declarations"]
    assert "quota.ceiling" in selected["declarations"]
    assert coverage["selection"] == "complete_prerequisite_closure"


def test_repaired_episode_stopping_again_cannot_loop(rig):
    rt, gw = rig
    key, uid, _ = start_repair(rt, gw)
    send_repair(rt, key, uid)
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    stop = stopped(True)
    stop["result"]["representation_issue"]["input_id"] = context["task"]["owner_inputs"][0]["id"]
    reply(rt, stop)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert done["execution"]["steps"][0]["status"] == "unresolved"
    with rt.store.db() as db:
        grants = [loads(r[0]) for r in db.execute("SELECT body FROM grants")]
    assert sum(g.get("representation_repair") is True for g in grants) == 1
    result = rt.interactions.get(key, uid)
    diagnostic = result["failure_diagnostics"]["items"][0]["diagnostic"]
    history = diagnostic["repair_history"]
    assert history["stop_reason"] == "representation_repair_limit_reached"
    assert history["calls"]["accounted_total"] == 3
    assert history["calls"]["objective_limit"] == 4
    assert history["calls"]["complete"] is True
    assert history["original_issue"]["authority"] == "provider_report_not_verified"
    assert history["subsequent_episode"]["issue"]["authority"] == "provider_report_not_verified"
    assert history["semantic_scope_verified"] is False
    assert result["teaching"]["steps"][0]["repair_history"] == history
    assert done["execution"]["summary"]["representation_repairs"][0]["stop_reason"] == history["stop_reason"]


def test_context_change_fences_queued_repair(rig):
    rt, gw = rig
    key, uid, _ = start_repair(rt, gw)
    current = rt.store.info(key)
    rt.store.change(key, current["policy_epoch"], mode="forward")
    job = rt.learning.claim()
    if job:
        with pytest.raises(RuntimeFault):
            rt.learning.authorize(job["grant_id"], job["lease"])
    rt.conversations.teaching.execution.tick()
    assert task(rt, key, uid)["status"] == "needs_input"
    assert query(rt, key, "quota.ceiling")["value"] == 2


def test_profile_bounds_and_historical_formats_are_independent():
    import json
    from pathlib import Path

    from jsonschema import Draft202012Validator

    from awm_adm.teaching.prompt import ASSESSED_PROMPT_FORMATS
    from awm_adm.teaching.provider_format import response_schema

    for temporal, name in [(True, "teaching-covered-reply"), (False, "teaching-legacy-covered-reply")]:
        schema = response_schema(temporal_evidence=temporal, assessed=True, reaffirmation=True, coverage=True)
        Draft202012Validator.check_schema(schema)
        assert schema == json.loads(
            (Path(__file__).parents[1] / "contracts" / f"{name}.schema.json").read_text()
        )
        old = response_schema(temporal_evidence=temporal, assessed=True, reaffirmation=True)
        assert "condition_coverage" not in old["properties"]
    assert ASSESSED_PROMPT_FORMATS["adm-teaching-preparation/36"] == "awm-adm-teaching-reply/8"
    assert ASSESSED_PROMPT_FORMATS["adm-teaching-preparation/38"] == "awm-adm-teaching-reply/10"


def test_repair_does_not_gain_attempts_when_only_one_is_left(rig):
    rt, gw = rig
    key, uid, _ = start_repair(rt, gw, attempts=2)
    t = task(rt, key, uid)
    assert t["execution"]["steps"][0]["status"] == "unresolved"
    assert "representation_repair" not in t["execution"]["steps"][0]
    with rt.store.db() as db:
        grants = [loads(r[0]) for r in db.execute("SELECT body FROM grants")]
    assert not any(g.get("representation_repair") for g in grants)


def test_same_task_accepted_child_is_preserved_when_repair_fails(rig):
    rt, gw = rig
    key, uid, prior = start_repair(rt, gw, mixed=True)
    original = deepcopy(task(rt, key, uid)["execution"]["steps"][0])
    assert original["status"] == "accepted"
    revision = rt.store.info(key)["revision_id"]
    send_repair(rt, key, uid, different_symbol=True)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert done["execution"]["steps"][0] == original
    assert done["execution"]["steps"][1]["status"] == "unresolved"
    assert done["specification"] == prior
    assert rt.store.info(key)["revision_id"] == revision
    assert rt.conversations.teaching.execution.summary(done)["accepted_ids"] == [original["id"]]


def test_attachment_coverage_is_bound_to_selected_original_bytes():
    budget = Budget()
    p = plan(["turn"])
    p["children"][0]["interfaces"] = {
        "policy.result": {"kind": "function", "params": {"selected": BOOL}, "returns": BOOL}
    }
    view = Headers(Model.empty(), p["children"][0]["interfaces"], budget)
    row = mapping()
    row["material_id"] = "upload_file"
    owner = [{"id": "turn", "text": "Learn the attached policy.", "attachments": [{"id": "file"}]}]
    material = [{"material_id": "upload_file", "content": "Preserve unselected items."}]
    result = check([row], p, owner, view, Model.empty(), budget, materials=material)
    assert result["conditions"][0]["material_id"] == "upload_file"
    owner[0]["attachments"] = []
    with pytest.raises(PreparationError) as err:
        check([row], p, owner, view, Model.empty(), budget, materials=material)
    assert err.value.diagnostic["code"] == "unknown_material_reference"


def test_repair_can_add_reserved_connected_components_in_one_atomic_child(rig):
    rt, gw = rig
    key, uid, prior = start_repair(rt, gw)
    _, _, context = ready_wire(rt)
    repair_context = context["representation_repair"]
    assert repair_context["checked_original_capacity"]["authority"] == "local_structural_check"
    name = repair_context["reserved_component_symbols"][0]
    before = rt.store.info(key)["revision_id"]
    send_repair(rt, key, uid, component=name)
    pump(rt, key, uid, lambda _: has_ready(rt))
    _, _, context = ready_wire(rt)
    assert context["task"]["repair_components"] == {"roots": ["policy.result"], "added": [name]}
    assert rt.store.info(key)["revision_id"] == before
    assert task(rt, key, uid)["specification"] == prior
    reply(
        rt,
        {
            "format": "adm-construction/1",
            "result": {
                "status": "draft",
                "summary": "One connected operation",
                "definitions": {
                    "policy.result": {
                        "body": wire_expression(
                            {
                                "op": "call",
                                "function": name,
                                "args": {"selected": {"op": "var", "name": "selected"}},
                            }
                        )
                    },
                    name: {"body": wire_expression({"op": "var", "name": "selected"})},
                },
                "declarations": [],
                "discard": [],
                "retractions": [],
            },
        },
    )
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    assert done["execution"]["steps"][0]["status"] == "accepted"
    history = rt.interactions.get(key, uid)["teaching"]["steps"][0]["repair_history"]
    assert history["interface_changes"]["added_components"] == [name]
    assert history["calls"]["accounted_total"] == 3
    assert query(rt, key, "quota.ceiling")["value"] == 2


@pytest.mark.parametrize("historical", [False, True])
def test_repair_cannot_add_unreserved_components_or_expand_historical_scope(rig, historical):
    rt, gw = rig
    key, uid, prior = start_repair(rt, gw)
    t = task(rt, key, uid)
    name = "unrelated.extra"
    if historical:
        name = prior["children"][0]["acquisition_contract"]["allowed_helpers"][0]
        t["specification"]["repair_policy"].pop("component_interfaces")
        with rt.store.db(key) as db:
            rt.conversations.teaching.save(db, t)
    before = rt.store.info(key)["revision_id"]
    send_repair(rt, key, uid, component=name)
    done = pump(rt, key, uid, lambda t: t["execution"]["phase"] == "narration")
    step = done["execution"]["steps"][0]
    assert step["representation_repair"]["failure_code"] == "representation_repair_scope_changed"
    assert rt.store.info(key)["revision_id"] == before
