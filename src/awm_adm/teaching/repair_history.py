"""Compact repair accounting and attributed issues, without exposing private drafts."""


def issue(diagnostic):
    report = (diagnostic or {}).get("provider_report") or {}
    value = report.get("representation_issue") or {}
    fields = {
        k: v[:512]
        for k in ("affected_symbol", "source_condition", "missing_distinction")
        if isinstance(v := value.get(k), str)
    }
    return {
        "authority": "provider_report_not_verified",
        "summary": report.get("summary", "")[:512],
        **fields,
        "truncated": bool(report.get("truncated"))
        or len(report.get("summary", "")) > 512
        or any(len(value.get(k, "")) > 512 for k in fields),
    }


def record_episode(step, episode, usage):
    repair = step.get("representation_repair")
    if repair and repair.get("status") == "checked":
        repair["episode_outcome"] = {
            "episode_id": episode["id"],
            "status": episode["status"],
            "reason": episode.get("reason"),
            "calls": usage["calls"],
            "unresolved_calls": usage.get("unresolved", 0),
            "issue": issue(episode.get("failure_diagnostics"))
            if episode.get("reason") == "representation_revision_requested"
            else None,
        }


def view(run, step):
    repair = step.get("representation_repair")
    if not repair:
        return None
    final = repair.get("episode_outcome")
    previous = repair.get("previous_calls")
    # A recorded grant is one accounted attempt, even if its remote outcome is
    # uncertain. A lost acknowledgement must not be presented as zero usage.
    preparation = 1 if repair.get("grant_id") else None if repair.get("provenance") else 0
    current = final["calls"] if final else 0 if repair["status"] != "checked" else None
    complete = all(type(v) is int for v in (previous, preparation, current))
    limit_reached = bool(final and final.get("reason") == "representation_revision_requested")
    return {
        "profile": "adm-representation-repair-history/1",
        "authority": "service_execution_record",
        "status": repair["status"],
        "repair_limit": 1,
        "repairs_started": 1,
        "original_episode_id": repair["original_episode_id"],
        "original_issue": issue(repair.get("diagnostic")),
        "interface_changes": repair.get("interface_changes"),
        "capacity_assessment": (repair.get("failure_diagnostics") or {})
        .get("assessment", {})
        .get("capacity_assessment"),
        "semantic_scope_verified": False,
        "subsequent_episode": final,
        "calls": {
            "original_construction": previous,
            "repair_preparation": preparation,
            "subsequent_construction": current,
            "accounted_total": previous + preparation + current if complete else None,
            "objective_limit": run.get("llm_limits", {}).get("learning_attempts"),
            "complete": complete,
            "measure": "reserved_or_used_calls_not_billing",
        },
        "stop_reason": "representation_repair_limit_reached"
        if limit_reached
        else repair.get("failure_code") or (final or {}).get("reason"),
        "automatic_retry": False,
    }


def diagnostic(run, step):
    value = step.get("failure_diagnostics")
    history = view(run, step)
    return {**value, "repair_history": history} if value and history else value
