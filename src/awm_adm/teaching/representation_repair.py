"""One durable re-preparation inside the original objective budget and authority."""

import base64

from ..engine.model import declaration_references
from ..learning.diagnostics import InputCapacityExceeded
from ..learning.service import fault, fingerprint
from ..llm_limits import captured_call
from ..providers.context_budget import prepare as fit_context
from ..providers.wire import make_wire, provenance
from ..runtime.protocol import loads
from .prompt import ASSESSED_PROMPT_FORMATS, specification


def begin(execution, key, task, step, episode):
    child = next(c for c in task["specification"]["children"] if c["id"] == step["id"])
    policy = task["specification"].get("repair_policy", {})
    attempts = task["execution"]["llm_limits"].get("learning_attempts", 2)
    diagnostic = episode.get("failure_diagnostics") or {}
    issue = (diagnostic.get("provider_report") or {}).get("representation_issue") or {}
    refs = issue.get("reference_checks", {})
    # Only known completed, attributable representation stops qualify. Historical
    # tasks, evidence failures, ambiguity and uncertain dispatches never replan.
    if (
        policy.get("representation_repairs", 0) != 1
        or step.get("representation_repair")
        or episode.get("reason") != "representation_revision_requested"
        or episode.get("provider_failure")
        or episode["usage"].get("unresolved")
        or not all(
            refs.get(k) is True
            for k in ("affected_symbol_in_contract", "input_id_in_task", "source_quote_in_input")
        )
        or issue.get("truncated_fields")
        or episode["usage"]["calls"] + 2 > attempts
        or child["kind"] not in {"capability", "correction"}
        or child.get("material")
        or any(step["id"] in c["depends_on"] for c in task["specification"]["children"])
        or execution.s.now() >= task["execution"]["deadline_ms"]
    ):
        return False
    execution.valid(key, task, remote=True)
    step["representation_repair"] = {
        "profile": "adm-representation-repair/1",
        "status": "queued",
        "original_episode_id": episode["id"],
        "original_contract_digest": fingerprint(child),
        "diagnostic": diagnostic,
        "previous_calls": episode["usage"]["calls"],
        "remaining_construction_calls": attempts - episode["usage"]["calls"] - 1,
        "operation_id": step["id"] + "-representation-repair",
        "automatic_retry_unknown": False,
    }
    step["status"] = "repairing"
    execution.persist(key, task)
    return True


def valid(execution, body):
    task = execution.t.get(body["adm"], body["teaching_task_id"])
    run = task["execution"]
    step = next(
        (
            s
            for s in run["steps"]
            if (s.get("representation_repair") or {}).get("operation_id") == body["operation_id"]
        ),
        None,
    )
    if (
        run["status"] != "running"
        or run["phase"] != "children"
        or not step
        or step["status"] != "repairing"
        or step["representation_repair"]["status"] != "awaiting_provider"
    ):
        fault("stale_context", "Task no longer owns representation preparation")
    execution.valid(body["adm"], task, remote=True)


def fail(execution, key, task, step, code, diagnostic=None):
    repair = step["representation_repair"]
    repair.update(status="failed", failure_code=code, failure_diagnostics=diagnostic)
    step.update(
        status="unresolved",
        reason="representation_revision_requested",
        failure_diagnostics={
            **repair["diagnostic"],
            "representation_repair": {
                "status": "failed",
                "code": code,
                "diagnostic": diagnostic,
                "original_episode_id": repair["original_episode_id"],
                "grant_id": repair.get("grant_id"),
                "automatic_retry": False,
            },
        },
    )
    execution.persist(key, task)
    return True


def prepare_request(execution, key, task, step, context_bytes):
    """Fit optional views before any dispatch fence; required repair scope stays exact."""
    repair = step["representation_repair"]
    run = task["execution"]
    original = next(c for c in task["specification"]["children"] if c["id"] == step["id"])
    selected_inputs = [i for i in task["inputs"] if i["id"] in original["input_ids"]]
    work = {**task, "context": run["context"]}
    execution.valid(key, task, remote=True)
    catalog = execution.t.compute(
        key, work, "teaching_catalog", capacity_interfaces=original["interfaces"], context_bytes=context_bytes
    )
    proposed_task = {
        **work,
        "inputs": selected_inputs,
        "objective": original["objective"],
        "context_bytes": context_bytes,
    }
    spec = specification(
        proposed_task, catalog["catalog"], catalog["requirements"], execution.rt.sources.policy(key)
    )
    spec["context"]["supplied_material"] = execution.s.intake.disclosed(key, task)
    spec["context"]["representation_repair"] = {
        "original_child": original,
        "checked_original_capacity": catalog["checked_capacity"],
        "reserved_component_symbols": (
            original["acquisition_contract"]["allowed_helpers"]
            if task["specification"].get("repair_policy", {}).get("component_interfaces")
            else []
        ),
        "completed_diagnostic": repair["diagnostic"],
        "instruction": "Prepare exactly this one unfinished child with the same required entry symbols, kinds, input IDs and requested meaning. Retain every condition. Change only its representation and condition coverage. No new source extraction, requirements, vocabulary, objectives or revisions to accepted children. Retain every original coverage anchor (symbol, input_id, material_id, source_quote, condition) and explicitly map the diagnostic source_condition too. Review the entire linked meaning, not only the reported defect: input distinctions, independent output obligations, alternatives, exceptions and preservation. Add separate coverage entries and isolated contrasts for independent clauses that a retained combined anchor does not exercise. Known requirements may use typed obligations without choosing an unstated implementation or claiming satisfaction. Review all interface input products and helper costs. checked_original_capacity is a receiver measurement of the OLD headers, not the cost of changed headers. For a resource limitation return exact capacity_candidate headers for measurement; do not substitute guessed arithmetic. Additional pure function interfaces may use only reserved_component_symbols, in this same atomic child, and must support the original operation and linked meaning. Keep entry symbols and kinds; parameters and outputs may use compact branch-specific variants. Do not add unrelated capabilities or split publication. Return empty aliases, parameters and value_aliases. If this cannot be done faithfully, report the unresolved issue instead of ready. The diagnostic is fallible, not new user authority.",
    }
    conn = execution.valid(key, task, remote=True)
    limits = captured_call(run)
    raw, estimate = make_wire(conn, spec, limits["max_output_tokens"])
    if estimate > limits["max_input_tokens"]:
        raise InputCapacityExceeded(estimate, limits["max_input_tokens"])
    return conn, spec, raw, estimate


def advance(execution, key, task, step):
    repair = step["representation_repair"]
    run = task["execution"]
    original = next(c for c in task["specification"]["children"] if c["id"] == step["id"])
    selected_inputs = [i for i in task["inputs"] if i["id"] in original["input_ids"]]
    work = {**task, "context": run["context"]}
    if repair["status"] == "queued":
        conn, spec, raw, estimate = fit_context(
            run, lambda size: prepare_request(execution, key, task, step, size)
        )
        limits = captured_call(run)
        if len(raw) > execution.rt.config.server.max_body_bytes:
            return fail(execution, key, task, step, "representation_repair_context_too_large")
        prov = provenance(spec, raw)
        # Write the dispatch fence first. An interrupted acknowledgement is never
        # a reason to dispatch a second call; its registry reservation is retained.
        repair.update(status="awaiting_provider", provenance=prov)
        execution.persist(key, task)
        gid = execution.learning.reserve(
            {
                "purpose": "task_preparation",
                "teaching_task_id": task["id"],
                "representation_repair": True,
                "operation_id": repair["operation_id"],
                "base_revision": run["context"]["revision_id"],
                "connection_id": conn["id"],
                "connection_version": conn["version"],
                "configuration_digest": conn["configuration_digest"],
                "wire": base64.b64encode(raw).decode(),
                "input_estimate": estimate,
                "limits": limits,
                "provenance": prov,
                "recorded_index": 0,
                "deadline": run["deadline_ms"] / 1000,
            },
            adm=key,
        )
        repair["grant_id"] = gid
        execution.persist(key, task)
        return True
    if not repair.get("grant_id"):
        return fail(execution, key, task, step, "interrupted_representation_handoff")
    with execution.store.db() as db:
        row = db.execute("SELECT body,outcome FROM grants WHERE id=?", (repair["grant_id"],)).fetchone()
    if not row or not row["outcome"]:
        if execution.s.now() >= run["deadline_ms"]:
            return fail(execution, key, task, step, "representation_repair_deadline")
        return False
    outcome = loads(row["outcome"])
    if outcome["status"] != "succeeded":
        from .provider_failure import preparation_failure

        detail = preparation_failure(repair["grant_id"], outcome, loads(row["body"])["limits"])
        return fail(execution, key, task, step, detail["code"], detail)
    execution.learning._grant_valid(loads(row["body"]))
    checked = execution.t.compute(
        key,
        work,
        "teaching_check",
        provider_text=outcome.get("text", ""),
        input_ids=original["input_ids"],
        owner_inputs=selected_inputs,
        supplied_material=execution.s.intake.disclosed(key, task),
        material_manifest=task.get("material_manifest"),
        reply_format=ASSESSED_PROMPT_FORMATS[repair["provenance"]["prompt_version"]],
        work_policy=task.get("work_policy"),
        construction_profile=task.get("construction_profile"),
        representation_profile=task.get("representation_profile"),
    )
    if "failure" in checked:
        return fail(execution, key, task, step, "invalid_representation_repair", checked["failure"])
    if checked["reply"]["status"] != "ready":
        return fail(execution, key, task, step, "representation_repair_unresolved", checked["reply"])
    plan = checked["plan"]
    children = plan["children"]
    child = children[0]
    original_symbols = set(original["interfaces"])
    added_symbols = set(child["interfaces"]) - original_symbols
    permitted = (
        set(original["acquisition_contract"]["allowed_helpers"])
        if task["specification"].get("repair_policy", {}).get("component_interfaces")
        else set()
    )
    if (
        len(children) != 1
        or plan["requirements"] is not None
        or any(plan["vocabulary"].values())
        or child["kind"] != original["kind"]
        or child["material"] is not None
        or child["input_ids"] != original["input_ids"]
        or not original_symbols <= set(child["interfaces"])
        or not added_symbols <= permitted
        or any(child["interfaces"][s]["kind"] != original["interfaces"][s]["kind"] for s in original_symbols)
        or any(child["interfaces"][s]["kind"] != "function" for s in added_symbols)
        or bool((checked.get("material_bindings") or [[]])[0])
    ):
        return fail(execution, key, task, step, "representation_repair_scope_changed")
    old_rows = (original.get("condition_coverage") or {}).get("conditions", [])
    new_rows = checked["condition_coverage"]["conditions"]

    def anchor(row):
        return tuple(row[k] for k in ("symbol", "input_id", "material_id", "source_quote", "condition"))

    issue = repair["diagnostic"]["provider_report"]["representation_issue"]
    if not {anchor(r) for r in old_rows} <= {anchor(r) for r in new_rows} or not any(
        r["symbol"] == issue["affected_symbol"]
        and r["input_id"] == issue["input_id"]
        and r["source_quote"] == issue["source_condition"]
        for r in new_rows
    ):
        return fail(execution, key, task, step, "representation_repair_condition_lost")
    # Accepted/pending siblings are not changed or silently given new dependencies.
    other_symbols = {
        s for c in task["specification"]["children"] if c["id"] != step["id"] for s in c["interfaces"]
    }
    if any(declaration_references(h) & other_symbols for h in child["interfaces"].values()):
        return fail(execution, key, task, step, "representation_repair_dependency_changed")
    repaired = {
        **original,
        **child,
        "id": original["id"],
        "acquisition_contract": checked["contracts"][0],
        "preserve_declarations": checked["preserve_declarations"][0],
        "condition_coverage": checked["condition_coverage"],
        **(
            {"repair_components": {"roots": sorted(original_symbols), "added": sorted(added_symbols)}}
            if added_symbols
            else {}
        ),
    }
    execution.valid(key, task, remote=True)
    repair.update(
        status="checked", child=repaired, contract_digest=fingerprint(repaired), semantic_scope_verified=False
    )
    changed = [
        {
            "symbol": symbol,
            "changed_fields": sorted(
                k
                for k in set(header) | set(original["interfaces"].get(symbol, {}))
                if header.get(k) != original["interfaces"].get(symbol, {}).get(k)
            ),
        }
        for symbol, header in child["interfaces"].items()
        if header != original["interfaces"].get(symbol)
    ]
    repair["interface_changes"] = {
        "authority": "local_structural_comparison",
        "items": changed[:8],
        "total": len(changed),
        "complete": len(changed) <= 8,
        "added_components": sorted(added_symbols),
        "original_contract_digest": repair["original_contract_digest"],
        "repaired_contract_digest": repair["contract_digest"],
    }
    step["previous_episodes"] = [repair["original_episode_id"]]
    # prepare_child creates a new immutable episode with only the remaining calls.
    execution.prepare_child(key, task, step, repaired)
    step["episode_id"] = None
    step.pop("failure_diagnostics", None)
    execution.persist(key, task)
    return True
