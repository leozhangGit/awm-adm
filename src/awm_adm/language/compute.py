"""Language checking runs in the existing bounded, network-free compute child."""

from ..contracts import IntentDraft
from ..engine import validate_snapshot
from ..engine.artifacts import digest
from ..engine.data import encode
from ..runtime.protocol import unpack
from ..wire import decode
from .models import Proposal
from .parser import catalog, check_query, parse, validate_vocabulary
from .vocabulary import effective_vocabulary


def compute(task, budget):
    checked = validate_snapshot(unpack(task["snapshot"]), budget=budget)
    model = checked["model"]
    if (
        model.version != task["context"]["theory_version"]
        or digest(encode(checked["support"])) != task["context"]["support_root"]
    ):
        raise ValueError("Language context does not match the accepted snapshot")
    if task["operation"] == "language_vocabulary":
        metadata, omitted = validate_vocabulary(model, task["vocabulary"], budget), []
    else:
        metadata, omitted = effective_vocabulary(model, task["vocabulary"], budget)
    from ..teaching.capabilities import index as capability_index

    cap_index = capability_index(checked, budget)
    cat = catalog(
        model,
        metadata,
        budget,
        utterance=task.get("catalog_utterance", task.get("utterance", "")),
        selection=task.get("catalog_selection"),
        max_bytes=task.get("context_bytes", 262144),
        capabilities=cap_index,
    )
    result = {"catalog": cat, "vocabulary_omissions": omitted, "work": budget.used}
    if task["operation"] == "language_reconcile_vocabulary":
        from ..runtime.output import registry_output

        result.update(
            checked_vocabulary=registry_output(metadata, budget),
            vocabulary_omissions=omitted[:100],
            vocabulary_omissions_complete=len(omitted) <= 100,
            vocabulary_omission_count=len(omitted),
            work=budget.used,
        )
        return result
    if task["operation"] == "language_ask_catalog":
        from ..conversations.history import snapshot_metadata

        if "catalog_utterance" in task:
            profiles, selection = snapshot_metadata(
                checked,
                budget,
                utterance=task["catalog_utterance"],
                max_bytes=task.get("context_bytes", 32768),
            )
            return {
                **result,
                "accepted_fact_projections": profiles,
                "accepted_catalog_selection": selection,
                "work": budget.used,
            }
        return {
            **result,
            "accepted_fact_projections": snapshot_metadata(checked, budget),
            "work": budget.used,
        }
    if task["operation"] in ("language_catalog", "language_vocabulary", "language_reconcile_vocabulary"):
        return result
    if task["operation"] == "language_revalidate":
        draft = IntentDraft.model_validate(task["draft"])
        if cat["digest"] != draft.catalog_digest or draft.status != "ready":
            raise ValueError("Interpretation catalog changed")
        check_query(model, draft.query.model_dump(), budget, task["result_ids"])
        return {**result, "work": budget.used, "valid": True}
    utterance = task["utterance"]
    proposal = None
    if task.get("provider_text") is not None:
        proposal = Proposal.model_validate(decode(task["provider_text"].encode()))
        if proposal.status != "ready":
            return {
                **result,
                "parsed": {
                    "status": proposal.status,
                    "query": None,
                    "assumptions": proposal.assumptions,
                    "clarification": proposal.clarification,
                    "choices": [],
                },
            }
        utterance = proposal.command
    parsed = parse(model, cat, utterance, budget, results=task["result_ids"])
    if proposal:
        parsed["assumptions"] = proposal.assumptions
    return {
        **result,
        "parsed": parsed,
        "proposed_command": proposal.command if proposal else None,
        "work": budget.used,
    }
