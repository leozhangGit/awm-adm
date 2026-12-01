"""Working capacity never changes mathematical admission or retained evidence."""

import json
from uuid import uuid4

import pytest

from awm_adm.capacity.policy import CapacityViolation
from awm_adm.engine import Budget, admit
from awm_adm.engine.data import encode
from awm_adm.language.models import Vocabulary
from awm_adm.language.parser import catalog
from awm_adm.runtime.protocol import dumps
from awm_adm.work_limits import TEACH_BYTES, WorkPolicy

from .interaction_support import plan, respond
from .test_application import app_runtime as app_runtime
from .test_application import client
from .test_direct_ask import recorded, work
from .test_large_artifact_views import model
from .test_learning_service import rig as rig
from .test_service_settings import change


def clarify(rt):
    assert rt.conversations.teaching.tick()
    respond(rt, {"status": "needs_clarification", "message": "Which finite scope?", "plan_json": None})


def test_eight_linked_originals_survive_preparation_and_ninth_is_precise(rig):
    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Eight inputs")["id"]
    revision = rt.store.info(key)["revision_id"]
    prior = None
    for index in range(8):
        prior = rt.interactions.submit(
            key,
            "teach",
            {
                "text": f"Source {index}: " + "x" * 14000,
                "reply_to": prior["id"] if prior else None,
            },
        )
        clarify(rt)
    task = rt.conversations.teaching.get(key, prior["id"])
    assert len(task["inputs"]) == 8
    assert 24576 < len(dumps(task["inputs"])) < TEACH_BYTES
    assert [i["text"][:9] for i in task["inputs"]] == [f"Source {i}:" for i in range(8)]
    before = rt.learning.usage()
    with client(rt) as http:
        failure = http.post(f"/api/v1/adms/{key}/teach", json={"text": "One more", "reply_to": prior["id"]})
        assert failure.status_code == 422
        detail = failure.json()["details"]
        assert detail["resource"] == "linked_messages"
        assert (detail["required"], detail["limit"]) == (9, 8)
        assert detail["provider_call_dispatched"] is False
        assert "Source scope" not in failure.json()["message"]
    assert rt.learning.usage() == before
    assert rt.store.info(key)["revision_id"] == revision


def test_exact_retained_byte_boundary_and_unicode_failure_do_not_create_work(rig):
    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Exact bytes")["id"]
    first = rt.interactions.submit(key, "teach", {"text": "x" * 65500})
    clarify(rt)
    previous = rt.conversations.teaching.get(key, first["id"])
    dummy = {"id": str(uuid4()), "text": ""}
    remaining = TEACH_BYTES - len(dumps([*previous["inputs"], dummy]))
    assert 0 < remaining < 65536
    for text in ("x" * (remaining + 1), "知" * 24000):
        before = rt.learning.usage()
        with pytest.raises(CapacityViolation) as error:
            rt.interactions.submit(key, "teach", {"text": text, "reply_to": first["id"]})
        assert error.value.diagnostic["resource"] == "retained_input_bytes"
        assert error.value.diagnostic["required"] > TEACH_BYTES
        assert rt.learning.usage() == before
    second = rt.interactions.submit(key, "teach", {"text": "x" * remaining, "reply_to": first["id"]})
    retained = rt.conversations.teaching.get(key, second["id"])
    assert len(dumps(retained["inputs"])) == TEACH_BYTES
    assert retained["inputs"][0] == previous["inputs"][0]


def test_eight_ids_can_form_a_checked_plan_and_original_is_disclosed_once(rig):
    import base64

    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Prepared scope")["id"]
    prior = None
    for i in range(8):
        prior = rt.interactions.submit(
            key, "teach", {"text": f"Finite premise {i}", "reply_to": prior["id"] if prior else None}
        )
        if i < 7:
            clarify(rt)
    task = rt.conversations.teaching.get(key, prior["id"])
    assert rt.conversations.teaching.tick()
    with rt.store.db() as db:
        grant = json.loads(db.execute("SELECT body FROM grants WHERE status='ready'").fetchone()[0])
    wire = json.loads(base64.b64decode(grant["wire"]))
    context = json.loads(wire["input"][0]["content"])
    assert context["inputs"] == task["inputs"]
    assert context["objective"]["input_id"] == task["inputs"][0]["id"]
    value = plan([i["id"] for i in task["inputs"]])
    respond(rt, {"status": "ready", "message": "Ready", "plan_json": json.dumps(value)})
    checked = rt.conversations.teaching.get(key, prior["id"])
    assert checked["status"] == "queued", checked.get("failure_diagnostics")
    assert checked["specification"]["children"][0]["acquisition_contract"]["max_bytes"] == 131072


def test_work_settings_capture_limits_and_preserve_original_work(rig):
    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Settings capture")["id"]
    first = rt.interactions.submit(key, "teach", {"text": "Original intention"})
    before = work(rt, key, first["id"])
    values = WorkPolicy(teach_input_bytes=4096, teach_messages=2, source_claims=7).model_dump()
    change(rt, model_work=values)
    assert work(rt, key, first["id"]) == before
    second = rt.interactions.submit(key, "teach", {"text": "New intention"})
    assert work(rt, key, second["id"])["work_policy"] == values
    with pytest.raises(CapacityViolation):
        rt.interactions.submit(key, "teach", {"text": "x" * 4096})
    assert rt.learning.usage()["calls"] == 0


def test_small_catalog_disclosure_is_replayable_and_not_complete():
    accepted = admit(model(500), budget=Budget(10000000, 30)).model
    meta = Vocabulary().model_dump()
    selected = catalog(accepted, meta, Budget(10000000, 30), utterance="sample.flag00400", max_bytes=8192)
    assert selected["selection"]["complete"] is False
    assert selected["selection"]["context_bytes"] == 8192
    assert len(encode(selected)) < 8192
    assert (
        catalog(accepted, selected["vocabulary"], Budget(10000000, 30), selection=selected["selection"])
        == selected
    )


def test_attachment_pages_reach_old_files_and_new_uploads_do_not_skip(rig):
    rt, _ = rig
    key = rt.create("Files")["id"]
    intake = rt.conversations.intake
    ids = []
    for i in range(105):
        ids.append(
            intake.upload(
                key,
                {
                    "idempotency_key": str(i),
                    "name": f"file-{i}.md",
                    "media_type": "text/markdown",
                    "content": f"record {i}",
                },
            )["id"]
        )
    first = intake.attachments(key)
    assert first["has_more"] and len(first["items"]) == 100
    intake.upload(
        key,
        {"idempotency_key": "new", "name": "latest.md", "media_type": "text/markdown", "content": "latest"},
    )
    second = intake.attachments(key, before=first["next_cursor"])
    assert not second["has_more"] and second["next_cursor"] is None
    assert {a["id"] for a in first["items"] + second["items"]} == set(ids)
    assert intake.attachments(key)["items"][0]["name"] == "latest.md"


def test_settings_reject_unsupported_work_limits_atomically(app_runtime):
    with client(app_runtime) as http:
        initial = http.get("/api/v1/settings").json()
        for field, value in (
            ("teach_messages", 9),
            ("teach_input_bytes", 131073),
            ("source_claims", 101),
            ("private_draft_bytes", 262145),
        ):
            response = http.put(
                "/api/v1/settings",
                json={
                    "expected_revision": initial["revision"],
                    "values": initial["values"]
                    | {"model_work": initial["values"]["model_work"] | {field: value}},
                },
            )
            assert response.status_code == 422
        assert http.get("/api/v1/settings").json() == initial


def test_source_claim_cap_is_captured_by_jobs_and_feeds(app_runtime):
    from .test_feeds import feed
    from .test_sources import fact, finish, ingest, install, job

    rt = app_runtime
    key = rt.create("Captured sources")["id"]
    install(rt, key)
    change(rt, model_work=WorkPolicy(source_claims=2).model_dump())
    f = feed(rt, key, enabled=False)
    source = ingest(rt, key, [fact(10), fact(11, 2024, 2026)])
    item = job(rt, key, source)
    assert item["max_claims"] == 2
    change(rt, model_work=WorkPolicy(source_claims=1).model_dump())
    assert finish(rt, key, item)["status"] == "extracted"
    assert rt.sources.feeds.get(key, f["id"])["work_policy"]["source_claims"] == 2
    newer = ingest(rt, key, [fact(10), fact(11, 2024, 2026)])
    assert finish(rt, key, job(rt, key, newer))["status"] == "failed"


def test_context_fit_keeps_mandatory_input_and_dispatches_at_most_once(rig):
    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Mandatory disclosure")["id"]
    change(rt, llm_call={"max_input_tokens": 1024, "max_output_tokens": 32768, "max_duration_ms": 360000})
    text = "Original material " + "x" * 2000
    submitted = rt.interactions.submit(key, "teach", {"text": text})
    assert rt.conversations.teaching.tick()
    result = rt.interactions.get(key, submitted["id"])
    assert result["status"] == "failed"
    assert result["failure_diagnostics"]["code"] == "input_capacity_exceeded"
    assert result["failure_diagnostics"]["provider_call_dispatched"] is False
    assert rt.conversations.teaching.get(key, submitted["id"])["inputs"][0]["text"] == text
    assert rt.learning.usage()["calls"] == 0


def test_preparation_capacity_failure_reports_consumed_provider_call(rig):
    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Bound interfaces")["id"]
    change(rt, model_work=WorkPolicy(teach_interfaces=1).model_dump())
    submitted = rt.interactions.submit(key, "teach", {"text": "Finite statements"})
    assert rt.conversations.teaching.tick()
    value = plan([work(rt, key, submitted["id"])["turn_id"]])
    interfaces = value["children"][0]["interfaces"]
    symbol, first = next(iter(interfaces.items()))
    interfaces[symbol + "_other"] = first
    respond(rt, {"status": "ready", "message": "Ready", "plan_json": json.dumps(value)})
    result = rt.interactions.get(key, submitted["id"])
    assert result["failure_code"] == "capacity_exceeded"
    assert result["failure_diagnostics"]["resource"] == "authored_interfaces"
    assert result["failure_diagnostics"]["provider_call_dispatched"] is True
    assert result["failure_diagnostics"]["publication_state"] == "unchanged"


def test_full_input_packet_and_32_intent_records_fit_ordinary_candidate():
    from awm_adm.engine import Instance, build_candidate
    from awm_adm.teaching.intent import attach, capture

    inputs = [{"id": str(i), "text": "x" * 30000} for i in range(4)]
    inputs[-1]["text"] += "x" * (TEACH_BYTES - len(dumps(inputs)))
    assert len(dumps(inputs)) == TEACH_BYTES
    task = {"id": "capacity-fixture", "conversation_id": "fixture", "created_at_ms": 0, "inputs": inputs}
    child = {"kind": "capability", "objective": "Bounded constants", "input_ids": [i["id"] for i in inputs]}
    definitions = {
        f"fixture.flag{i}": {
            "kind": "function",
            "params": {},
            "returns": {"kind": "bool"},
            "body": {"op": "literal", "value": True},
        }
        for i in range(32)
    }
    evidence, support = attach(capture(task, child), definitions, {}, [], None)
    instance = Instance()
    candidate = build_candidate(
        instance._model,
        definitions,
        candidate_id="capacity-fixture",
        evidence=evidence,
        evidence_by_symbol=support,
    )
    instance.receive(candidate, review_required=False)
    assert instance.decide_next()["status"] == "accepted"


def test_settings_local_request_discovery_and_existing_work_are_consistent(rig):
    from awm_adm.capacity.maintenance import limits

    rt, gw = rig
    recorded(rt, gw, {})
    key = rt.create("Pinned request limits")["id"]
    original = rt.interactions.submit(key, "ask", {"text": "What is known?"})
    captured = work(rt, key, original["id"])
    before = dict(captured["request_limits"])
    lower = {**before, "max_states": 3, "max_search_bytes": 1024}
    change(rt, local_request=lower)
    with client(rt) as http:
        assert http.get("/api/v1/system").json()["request_limits"] == lower
    assert limits(rt, captured)["max_states"] == before["max_states"]
    assert rt.limits() == lower
    assert work(rt, key, original["id"]) == captured
