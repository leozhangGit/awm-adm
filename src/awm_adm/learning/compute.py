"""Bounded adapters around the owned acquisition and admission core."""

import base64

from ..engine import (
    build_candidate,
    construction,
    validate_snapshot,
)
from ..engine.acquisition import check_proposal, validate_contract
from ..engine.candidates import CandidatePackage
from ..engine.diagnostics import bounded, capture
from ..engine.errors import ADMError, ResourceLimit
from ..providers.acquisition_format import SERVICE_STOPS, decode
from ..providers.wire import make_wire, provenance, specification
from ..runtime.protocol import pack, unpack
from ..teaching.construction_policy import check_helpers
from . import preservation
from .feedback import provider_request
from .representation import provider_report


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
        if task.get("learning_budget") is not None:
            context["learning_budget"] = task["learning_budget"]
        if local_preservation:
            context["task"] = {
                k: v
                for k, v in context["task"].items()
                if k not in {"preserve_declarations", "preservation_instructions"}
            }
            context["task"]["local_preservation"] = {
                "count": len(retained),
                "instruction": "Keep requested interfaces fixed and use only permitted fresh helpers. The receiver will preserve unchanged accepted dependent definitions locally and revalidate the complete candidate.",
            }
        if body["disclose_model"]:
            if local_preservation:
                from ..teaching.coverage import Condition
                from ..teaching.provider_format import ReviewedCondition

                coverage = body["task"].get("condition_coverage")
                dependencies = set()
                if coverage is not None:
                    for row in coverage["conditions"]:
                        budget.tick()
                        schema = ReviewedCondition if "contrast" in row else Condition
                        dependencies.update(schema.model_validate(row).dependencies)
                context["model"], context["model_selection"] = preservation.selected_model(
                    base, contract, budget, dependencies=dependencies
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
            value = decode(output.encode(), budget, contract, construction=body["construction"])
            diagnostic["provider_report"] = provider_report(
                value.get("summary", ""), value.get("representation_issue"), body["task"]
            )
            if value.get("status") in {"needs_evidence", *SERVICE_STOPS}:
                return {
                    "status": value["status"],
                    "diagnostic": diagnostic,
                    "failure_diagnostics": provider_request(value["status"]),
                    "work": budget.used,
                }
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
                check_helpers(body, base, contract, merged["declarations"])
                if not local_preservation:
                    preservation.check(merged, retained)
                from .helper_feasibility import check as check_helper_feasibility

                feasibility = check_helper_feasibility(body, base, contract, merged["declarations"], budget)
                if feasibility is not None:
                    diagnostic["helper_feasibility"] = feasibility
                draft = merged
                construction.complete(draft, contract, base, budget)
                from .repair_components import check as check_components

                check_components(body["task"].get("repair_components"), draft["declarations"], budget)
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
            from ..teaching import cases

            suite = body["task"].get("task_cases")
            if suite is not None:
                try:
                    record = cases.execute(
                        instance._model, suite, body["task"].get("condition_coverage"), context, budget
                    )
                except ResourceLimit as error:
                    return {
                        "status": "inconclusive",
                        "decision": {"report": {"error": error.as_dict()}, "stage": "task_cases"},
                        "work": budget.used,
                    }
                result["task_case_check"] = record
                if record["status"] == "inconclusive":
                    return {
                        "status": "inconclusive",
                        "decision": {"report": {"error": record["error"]}, "stage": "task_cases"},
                        "task_case_check": record,
                        "work": budget.used,
                    }
                if record["status"] == "mismatch":
                    return {
                        "status": "invalid",
                        "decision": {
                            "report": {"error": cases.mismatch(record, suite)},
                            "stage": "task_cases",
                        },
                        "task_case_check": record,
                        "work": budget.used,
                    }
            from ..sources.compute import projected
            from .changes import publication_effects

            if task.get("reaffirmation"):
                from ..teaching.reaffirmation import unchanged

                result["reaffirmation"] = unchanged(current["model"], instance._model, task["reaffirmation"])
            if suite is not None and not task.get("reaffirmation"):
                from ..teaching.capabilities import publish

                try:
                    result["capability_metadata"] = publish(
                        instance, body, task.get("teaching_intent"), record, budget
                    )
                except ResourceLimit as error:
                    return {
                        "status": "inconclusive",
                        "decision": {"report": {"error": error.as_dict()}, "stage": "capability_metadata"},
                        "task_case_check": record,
                        "work": budget.used,
                    }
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
