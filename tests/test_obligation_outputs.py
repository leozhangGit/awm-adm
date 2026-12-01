"""Requirements with alternatives remain distinct from implementation and truth."""

from awm_adm.engine import Budget, Model, admit
from awm_adm.teaching.compute import Headers
from awm_adm.teaching.coverage import check
from awm_adm.teaching.prompt import ASSESSED_PROMPT_FORMATS, specification
from awm_adm.teaching.repair_history import view

from .interaction_support import plan


def test_typed_obligation_retains_alternatives_without_selecting_one_or_claiming_satisfaction():
    source = "Before export, encrypt or redact; the implementation choice remains open."
    result = {"obligation": "encrypt_or_redact", "satisfaction": "not_evaluated"}
    header = {
        "kind": "function",
        "params": {},
        "returns": {
            "kind": "record",
            "fields": {
                "obligation": {"kind": "enum", "values": ["encrypt_or_redact", "none"]},
                "satisfaction": {"kind": "enum", "values": ["not_evaluated", "satisfied", "violated"]},
            },
        },
    }
    p = plan(["turn"])
    p["children"][0]["interfaces"] = {"export.requirement": header}
    budget = Budget()
    mapping = {
        "symbol": "export.requirement",
        "input_id": "turn",
        "material_id": None,
        "source_quote": source,
        "condition": "Either protection method is permitted; one is required.",
        "mapping": "unconditional",
        "input_paths": [],
        "dependencies": [],
        "result_meaning": "An obligation with two alternatives, not a selected implementation or satisfaction claim.",
        "cases": [
            {
                "inputs_json": "{}",
                "result_json": '{"obligation":"encrypt_or_redact","satisfaction":"not_evaluated"}',
            }
        ],
    }
    coverage = check(
        [mapping],
        p,
        [{"id": "turn", "text": source}],
        Headers(Model.empty(), p["children"][0]["interfaces"], budget),
        Model.empty(),
        budget,
    )
    assert coverage["semantic_scope_verified"] is False
    admission = admit(
        {
            "profile": "finite-v0",
            "declarations": {
                "export.requirement": {
                    **header,
                    "body": {
                        "op": "record",
                        "fields": {
                            k: {"op": "literal", "value": v, "type": header["returns"]["fields"][k]}
                            for k, v in result.items()
                        },
                    },
                },
            },
        }
    )
    assert admission.status == "accepted", admission.report
    assert admission.model.call("export.requirement", {})["value"] == result


def test_preparation_guidance_is_shared_and_retains_historical_decoders():
    spec = specification({"objective": "Retain a requirement", "inputs": []}, {}, None, None)
    assert "Review output obligations as well as input distinctions" in spec["instructions"]
    assert "independent output obligations" in spec["instructions"]
    assert (
        ASSESSED_PROMPT_FORMATS["adm-teaching-preparation/40"]
        == ASSESSED_PROMPT_FORMATS["adm-teaching-preparation/38"]
    )
    assert (
        ASSESSED_PROMPT_FORMATS["adm-teaching-preparation/41"]
        == ASSESSED_PROMPT_FORMATS["adm-teaching-preparation/39"]
    )


def test_historical_or_interrupted_repair_does_not_invent_complete_accounting():
    run = {"llm_limits": {"learning_attempts": 8}}
    step = {
        "representation_repair": {
            "status": "checked",
            "original_episode_id": "old",
            "grant_id": "grant",
            "previous_calls": 1,
        }
    }
    result = view(run, step)
    assert result["calls"]["accounted_total"] is None
    assert result["calls"]["complete"] is False
    assert result["interface_changes"] is None
    step["representation_repair"].update(status="failed", provenance={"request_hash": "captured"})
    step["representation_repair"].pop("grant_id")
    assert view(run, step)["calls"]["repair_preparation"] is None
    assert view(run, {}) is None
