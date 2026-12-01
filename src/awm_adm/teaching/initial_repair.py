"""One measured preparation revision, charged to the objective's attempt allocation."""

from ..runtime.protocol import dumps, loads
from .diagnostics import PreparationError


def retained_meaning(original, checked):
    old, new = original["plan"], checked["plan"]
    if len(new["children"]) != 1 or new["requirements"] is not None:
        return False
    a, b = old["children"][0], new["children"][0]
    reserved = set(original["contracts"][0]["allowed_helpers"])
    if (
        a["kind"] != b["kind"]
        or a["input_ids"] != b["input_ids"]
        or b.get("material")
        or not set(a["interfaces"]) <= set(b["interfaces"])
        or not set(b["interfaces"]) - set(a["interfaces"]) <= reserved
        or any(a["interfaces"][s]["kind"] != b["interfaces"][s]["kind"] for s in a["interfaces"])
        or any(b["interfaces"][s]["kind"] != "function" for s in set(b["interfaces"]) - set(a["interfaces"]))
    ):
        return False

    def anchor(row):
        return tuple(row[k] for k in ("symbol", "input_id", "material_id", "source_quote", "condition"))

    rows = {anchor(r): r for r in checked["condition_coverage"]["conditions"]}
    remappings = []
    for position, row in enumerate(original["condition_coverage"]["conditions"]):
        revised = rows.get(anchor(row))
        if revised is None or len(revised["cases"]) < len(row["cases"]):
            return False
        before, after = a["interfaces"][row["symbol"]], b["interfaces"][row["symbol"]]
        for case_index, case in enumerate(row["cases"]):
            replacement = revised["cases"][case_index]
            # Changed carriers can require a new encoding. Unchanged carriers
            # cannot be used to quietly change an example's inputs or answer.
            if before.get("params") == after.get("params") and dumps(loads(case["inputs_json"])) != dumps(
                loads(replacement["inputs_json"])
            ):
                return False
            if before.get("returns") == after.get("returns") and dumps(loads(case["result_json"])) != dumps(
                loads(replacement["result_json"])
            ):
                return False
            remappings.append(
                {"condition": position, "case": case_index, "before": case, "after": replacement}
            )
    checked["initial_case_remappings"] = {
        "authority": "receiver_recorded_positions",
        "semantic_scope_verified": False,
        "cases": remappings,
    }
    return True


def handle(service, key, work, task, checked):
    """True means durably queued for exactly one new preparation; no execution yet."""
    repair = task.get("initial_representation_repair")
    if repair:
        if checked.get("reply", {}).get("status") != "ready":
            return False
        if not retained_meaning(repair["original"], checked):
            raise PreparationError("representation", "representation_repair_scope_changed")
        a, b = repair["original"]["plan"]["children"][0], checked["plan"]["children"][0]
        added = set(b["interfaces"]) - set(a["interfaces"])
        if added:
            checked["initial_repair_components"] = {"roots": sorted(a["interfaces"]), "added": sorted(added)}
        repair.update(
            status="checked", grant_id=work["grant_id"], case_remappings=checked["initial_case_remappings"]
        )
        with service.store.db(key) as db:
            service.save(db, task)
        return False
    measurement = checked.get("representation_assessment", {})
    if measurement.get("status") != "lower_bound_exceeds_budget":
        return False
    p = checked["plan"]
    eligible = (
        len(p["children"]) == 1
        and p["requirements"] is None
        and p["children"][0]["kind"] in {"capability", "correction"}
        and not p["children"][0].get("material")
        and not any(checked.get("material_bindings") or [])
        and not any(i.get("attachments") for i in task["inputs"])
        and task["llm_limits"].get("learning_attempts", 2) >= 2
        and checked.get("condition_coverage") is not None
    )
    if not eligible:
        error = PreparationError("representation", "representation_capacity_exceeded")
        error.diagnostic.update(
            checked_capacity=measurement,
            repair_eligibility="independent_executable_objective_required",
            automatic_replanning=False,
        )
        raise error
    task["initial_representation_repair"] = {
        "profile": "adm-initial-representation-repair/1",
        "status": "queued",
        "original": checked,
        "initial_grant_id": work["grant_id"],
        "calls_from_objective": 1,
        "semantic_scope_verified": False,
        "automatic_retry_unknown": False,
    }
    work["status"] = "queued"
    with service.store.db(key) as db, service.store.transaction(db):
        service.save(db, task)
        service.s._save_work(db, key, work, "conversation.queued")
    return True


def context(task):
    repair = task.get("initial_representation_repair")
    if not repair:
        return None
    original = repair["original"]
    return {
        "original_plan": original["plan"],
        "condition_coverage": original["condition_coverage"],
        "checked_capacity": original["representation_assessment"],
        "reserved_component_symbols": original["contracts"][0]["allowed_helpers"],
        "instruction": "Prepare this same single objective with a smaller faithful representation. Keep entry symbols/kinds, exact input identities and every condition/source anchor. Remap all existing examples explicitly in their original per-condition order to changed typed inputs and outputs; do not drop cases or their meaning. Preserve exact inputs_json when parameters are unchanged and result_json when the return type is unchanged. Additional connected pure function interfaces may use only reserved_component_symbols. Do not invent observations, change knowledge intent, add requirements or source work, weaken conditions, or increase budgets. The local capacity measurement is a lower bound for the OLD interfaces; changed interfaces will be remeasured. This consumes the same single representation repair allowed during construction; no further representation repair is available.",
    }
