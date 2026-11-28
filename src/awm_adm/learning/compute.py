"""Bounded adapters around the owned acquisition and admission core."""

import base64

from ..engine import (
    build_candidate,
    construction,
    construction_format,
    provider_format,
    validate_snapshot,
)
from ..engine.acquisition import check_proposal, validate_contract
from ..engine.candidates import CandidatePackage
from ..engine.diagnostics import bounded, capture
from ..engine.errors import ADMError
from ..providers.wire import make_wire, provenance, specification
from ..runtime.protocol import pack, unpack
from . import preservation


def package(value):
    return CandidatePackage(
        base64.b64decode(value["envelope"], validate=True),
        {k: base64.b64decode(v, validate=True) for k, v in value["attachments"].items()},
    )


def transport(value):
    return {
        "envelope": base64.b64encode(value.envelope).decode(),
        "attachments": {k: base64.b64encode(v).decode() for k, v in value.attachments.items()},
    }


def compute(task, budget):
    operation = task["operation"]
    checked = validate_snapshot(unpack(task["snapshot"]), budget=budget)
    base = checked["model"]
    body = task["body"]
    contract = validate_contract(body["task"]["acquisition_contract"])
    if operation == "learning_reaffirm":
        from ..teaching.reaffirmation import candidate

        value, declarations = candidate(
            checked, task.get("reaffirmation"), task.get("teaching_intent"), task["candidate_id"], budget
        )
        return {
            "status": "complete",
            "package": transport(value),
            "preview": {"declarations": declarations, "retractions": []},
            "work": budget.used,
        }
    draft = task.get("draft") or (construction.seed(contract) if body["construction"] else None)
    retained = preservation.bodies(body, base, contract, budget)
    local_preservation = body["task"].get("preservation_profile") == preservation.PROFILE
    if retained:
        if not body["construction"]:
            raise ValueError("Dependent preservation requires private construction")
        if not local_preservation and not task.get("draft"):
            draft = preservation.seed(draft, retained, base, contract, budget)
        if not local_preservation:
            preservation.check(draft, retained)
    if operation == "learning_prepare":
        context = {
            "task": {**body["task"], "acquisition_contract": contract},
            "accepted_theory": base.version,
            "feedback": task.get("feedback", []),
        }
        if local_preservation:
            context["task"] = {
                k: v
                for k, v in context["task"].items()
                if k not in {"preserve_declarations", "preservation_instructions"}
            }
            context["task"]["local_preservation"] = {
                "count": len(retained),
                "instruction": "Propose only the requested interfaces. The receiver will preserve unchanged accepted dependent definitions locally and revalidate the complete candidate.",
            }
        if body["disclose_model"]:
            if local_preservation:
                context["model"], context["model_selection"] = preservation.selected_model(
                    base, contract, budget
                )
            else:
                context["model"] = base.document()
        if draft:
            context["construction"] = construction.view(draft, contract)
        spec = specification(context, construction=body["construction"])
        raw, estimate = make_wire(task["connection"], spec, body["call_limits"]["max_output_tokens"])
        return {
            "wire": base64.b64encode(raw).decode(),
            "input_estimate": estimate,
            "provenance": provenance(spec, raw),
            "draft": draft,
            "work": budget.used,
        }
    if operation == "learning_decode":
        output = task["outcome"]["text"]
        diagnostic = capture(output, semantic=True)
        try:
            value = (
                construction_format.decode_update(output.encode(), budget, contract)
                if body["construction"]
                else provider_format.decode_proposal(output.encode(), budget, contract)
            )
            if value.get("status") == "needs_evidence":
                return {"status": "needs_evidence", "diagnostic": diagnostic, "work": budget.used}
            evidence = {
                "artifact_kind": "evidence",
                "evidence_kind": "provider_statement",
                "origin": "awm-adm:acquisition",
                "scope": "Untrusted proposal; checked locally before publication. No external truth claim.",
                "content": {"provenance": task["provenance"], "summary": value.get("summary", "Acquisition")},
            }
            if body["construction"]:
                merged = construction.merge(
                    draft, {"draft": value["draft"], "evidence": [evidence]}, contract, budget
                )
                if not local_preservation:
                    preservation.check(merged, retained)
                draft = merged
                construction.complete(draft, contract, base, budget)
                declarations, retractions = draft["declarations"], draft["retractions"]
                sources, support = list(draft["evidence"].values()), draft["support"]
            else:
                declarations = {entry["symbol"]: entry["body"] for entry in value["declarations"]}
                if len(declarations) != len(value["declarations"]):
                    from ..engine.errors import InvalidIR

                    raise InvalidIR("Duplicate declaration symbol")
                retractions = value["retractions"]
                check_proposal(declarations, retractions, contract, budget)
                sources, support = [evidence], None
            from ..teaching.intent import attach as attach_intent
            from ..teaching.intent import retain_support

            if local_preservation and len(retained) <= 32:
                declarations, sources, support = preservation.assemble(
                    declarations, retained, sources, support, base
                )
            referenced_preservation = local_preservation and len(retained) > 32
            sources, support = retain_support(
                checked, {} if referenced_preservation else retained, sources, support
            )

            sources, support = attach_intent(
                task.get("teaching_intent"), declarations, retained, sources, support
            )
            candidate = build_candidate(
                base,
                declarations,
                candidate_id=task["candidate_id"],
                evidence=sources,
                retractions=retractions,
                evidence_by_symbol=support,
            )
            return {
                "status": "complete",
                "package": transport(candidate),
                "preview": {"declarations": declarations, "retractions": retractions},
                "local_preservation": preservation.binding(base, retained)
                if referenced_preservation
                else None,
                "draft": draft,
                "diagnostic": diagnostic,
                "work": budget.used,
            }
        except ADMError as error:
            return {
                "status": "partial" if error.code == "draft_incomplete" else "invalid",
                "draft": draft,
                "diagnostic": {**diagnostic, "error": bounded(error.as_dict())},
                "work": budget.used,
            }
    if operation == "learning_admit":
        current = validate_snapshot(unpack(task["current_snapshot"]), budget=budget)
        context = task["context"]
        from ..runtime.resume import owned_instance

        instance = owned_instance(current, context, task["receipt_sequence"])
        instance._models[base.version] = base
        incoming = package(task["package"])
        if local_preservation and len(retained) > 32:
            incoming = preservation.expand(incoming, checked, retained, budget)
        instance.receive(incoming, review_required=False)
        decision = instance.decide_next(budget=budget)
        result = {
            "status": decision["status"],
            "decision": bounded(decision["decision"]),
            "work": budget.used,
        }
        if decision["status"] == "accepted":
            from ..sources.compute import projected
            from .changes import publication_effects

            if task.get("reaffirmation"):
                from ..teaching.reaffirmation import unchanged

                result["reaffirmation"] = unchanged(current["model"], instance._model, task["reaffirmation"])
            after = {"model": instance._model, "support": instance._support, "blobs": instance._blobs}
            projected(after, budget)
            result["effects"] = publication_effects(current, instance, budget)
            result.update(
                snapshot=pack(instance.export_snapshot(budget=budget, large=True), budget=budget),
                context=instance.info(),
                work=budget.used,
            )
        return result
    raise ValueError("Unknown learning computation")
