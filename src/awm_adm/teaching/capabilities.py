"""Portable descriptive evidence. It adds no executable declarations or proof authority."""

from ..engine.artifacts import digest
from ..engine.data import MAX_BYTES, encode, read_json, thaw
from ..engine.errors import InvalidIR, ResourceLimit
from .capability_models import CapabilityDescription
from .case_models import TaskCaseCheck
from .cases import closure

PROFILE = "adm-capability-description/1"
ORIGIN = "awm-adm:capability-description"
MAX_DESCRIPTION_BYTES = 32768


def evidence(profile, content):
    return {
        "artifact_kind": "evidence",
        "evidence_kind": "observation",
        "origin": ORIGIN,
        "scope": "Receiver-recorded task metadata; provider meanings are not certified. Imported checks are historical evidence, not proof authority.",
        "content": {"profile": profile, **content},
    }


def publish(instance, body, intent, check, budget):
    """Extend only new private publication origins after all semantic checks pass.

    Origins/evidence remain ordinary opaque snapshot artifacts. Executable model,
    prior origins, conformance and receiver admission decisions are untouched.
    The durable service revision/receipt binds the resulting support root.
    """
    task = body["task"]
    if "task_cases" not in task:
        return
    coverage = task.get("condition_coverage")
    rows = (coverage or {}).get("conditions", [])
    shared = evidence(
        "adm-capability-task/1", {"coverage": coverage, "suite": task["task_cases"], "case_check": check}
    )
    # Bound the shared artifact before staging. Never silently truncate cases.
    if len(encode(shared)) > MAX_BYTES:
        raise ResourceLimit("Capability task metadata exceeds its artifact bound")
    shared_id = instance._put(instance._blobs, shared)
    intent_inputs = (intent or {}).get("inputs", [])
    roles = sorted({i.get("knowledge_intent", {}).get("role", "unspecified") for i in intent_inputs})
    installed = []
    for symbol in task["acquisition_contract"]["required_symbols"]:
        budget.tick()
        if symbol not in instance._support:
            continue
        origin = thaw(read_json(instance._blobs[instance._support[symbol]]))
        declaration = instance._model.declaration(symbol)
        relevant = [r for r in rows if r["symbol"] == symbol]
        abbreviated = ["purpose"] if len(task.get("description", "")) > 2000 else []
        if len(relevant) > 32:
            abbreviated.append("outputs")
        for name in declaration.get("params", {}):
            if (
                sum(any(p == name or p.startswith(name + "/") for p in r["input_paths"]) for r in relevant)
                > 8
            ):
                abbreviated.append(f"inputs.{name}.meaning")
        content = {
            "symbol": symbol,
            "definition_digest": instance._model.declaration_digest(symbol),
            "dependencies": closure(instance._model, [symbol], budget),
            "purpose": task.get("description", "")[:2000],
            "fields_abbreviated": abbreviated,
            "inputs": [
                {
                    "path": name,
                    "type": thaw(kind),
                    "origin": "caller_supplied_when_invoked",
                    "meaning": [
                        r["condition"]
                        for r in relevant
                        if any(path == name or path.startswith(name + "/") for path in r["input_paths"])
                    ][:8],
                }
                for name, kind in declaration.get("params", {}).items()
            ],
            "outputs": [
                {
                    "path": "",
                    "meaning": r["result_meaning"],
                    "role": "conditional_obligation"
                    if r["mapping"] == "conditional_result"
                    else "provider_described_value",
                }
                for r in relevant
            ][:32],
            "scope": "Accepted finite definition; meanings and completeness are provider-proposed. Supplied inputs do not authenticate observations or establish satisfaction of a recalled obligation.",
            "knowledge_intent_roles": roles,
            "shared_task_artifact": shared_id,
            "condition_indexes": [i for i, r in enumerate(rows) if r["symbol"] == symbol],
            "interpretation_authority": "provider_proposed",
            "semantic_scope_verified": False,
            "external_truth": "not_established",
            "human_review": "not_established",
        }
        note = evidence(PROFILE, content)
        CapabilityDescription.model_validate(note["content"])
        if len(encode(note)) > MAX_DESCRIPTION_BYTES:
            raise ResourceLimit("Capability description exceeds its artifact bound")
        key = instance._put(instance._blobs, note)
        origin["evidence"] = list(dict.fromkeys([*origin["evidence"], shared_id, key]))
        instance._support[symbol] = instance._put(instance._blobs, origin)
        installed.append(key)
    instance._check_retention(instance._blobs)
    return {"descriptions": installed, "task_artifact": shared_id}


def describe(model, symbol, origin, blobs, budget):
    """Bounded derived index row; malformed imported opaque evidence is not trusted."""
    found, invalid = [], 0
    for key in origin.get("evidence", []):
        budget.tick()
        note = thaw(read_json(blobs[key]))
        c = note.get("content")
        if not isinstance(c, dict) or c.get("profile") != PROFILE:
            continue
        try:
            CapabilityDescription.model_validate(c, strict=True)
            if (
                len(encode(note)) > MAX_DESCRIPTION_BYTES
                or c["symbol"] != symbol
                or c["definition_digest"] != model.declaration_digest(symbol)
            ):
                raise ValueError("Binding mismatch")
            if (
                c["semantic_scope_verified"] is not False
                or c["interpretation_authority"] != "provider_proposed"
            ):
                raise ValueError("Invalid interpretation authority")
            params = thaw(model.declaration(symbol).get("params", {}))
            if len(c["inputs"]) != len(params) or encode(
                {i["path"]: i["type"] for i in c["inputs"]}
            ) != encode(params):
                raise ValueError("Description inputs differ from the declaration")
            current = c["dependencies"] == closure(model, [symbol], budget)
            shared_id = c["shared_task_artifact"]
            if shared_id not in origin["evidence"]:
                raise ValueError("Unlinked metadata")
            shared = thaw(read_json(blobs[shared_id]))["content"]
            if shared["profile"] != "adm-capability-task/1":
                raise ValueError("Wrong metadata profile")
            from .cases import verify

            verify(shared["suite"], shared["coverage"])
            if c["condition_indexes"] != [
                i
                for i, row in enumerate((shared["coverage"] or {}).get("conditions", []))
                if row["symbol"] == symbol
            ]:
                raise ValueError("Invalid condition references")
            record = shared["case_check"]
            checked = record is not None
            if checked:
                TaskCaseCheck.model_validate(record, strict=True)
                if (
                    record["suite_digest"] != shared["suite"]["digest"]
                    or record["total"] != len(shared["suite"]["cases"])
                    or record["executed"] != len(record["results"])
                    or record["executed"] > record["total"]
                    or [r["index"] for r in record["results"]] != list(range(record["executed"]))
                ):
                    raise ValueError("Invalid historical check binding or counts")
                complete = record["error"] is None and record["executed"] == record["total"]
                passed = complete and all(r["passed"] for r in record["results"])
                status = (
                    "inconclusive"
                    if record["error"] is not None
                    else "passed"
                    if passed and record["results"]
                    else "not_applicable"
                    if passed
                    else "mismatch"
                )
                if record["complete"] != complete or record["status"] != status:
                    raise ValueError("Inconsistent historical check status")
            found.append(
                {
                    **c,
                    "artifact_id": key,
                    "dependencies_current": current,
                    "case_assurance": "historical_record" if checked else "unavailable",
                    "recorded_case_status": record.get("status") if checked else None,
                    "case_status_authority": "retained_evidence_not_reexecuted",
                }
            )
        except (KeyError, TypeError, ValueError, AttributeError, InvalidIR):
            invalid += 1
    return {
        "status": "available"
        if len(found) == 1 and not invalid
        else "conflicting"
        if len(found) > 1
        else "invalid"
        if invalid
        else "unavailable",
        "descriptions": found[:1] if len(found) == 1 and not invalid else [],
        "invalid_count": invalid,
    }


def index(checked, budget):
    model, rows = checked["model"], {}
    for symbol, origin_id in checked["support"].items():
        budget.tick()
        origin = thaw(read_json(checked["blobs"][origin_id]))
        rows[symbol] = describe(model, symbol, origin, checked["blobs"], budget)
    return {
        "profile": "adm-capability-discovery/1",
        "status": "ready",
        "theory_root": model.version,
        "support_root": digest(encode(checked["support"])),
        "rows": rows,
    }


def compact(description):
    """A bounded language view, never the full evidence or task transcript."""
    return {
        k: description[k]
        for k in (
            "artifact_id",
            "purpose",
            "fields_abbreviated",
            "inputs",
            "outputs",
            "scope",
            "knowledge_intent_roles",
            "dependencies_current",
            "interpretation_authority",
            "semantic_scope_verified",
            "case_assurance",
            "recorded_case_status",
            "case_status_authority",
        )
    }
