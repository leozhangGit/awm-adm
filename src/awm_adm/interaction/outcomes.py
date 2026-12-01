"""One additive workflow summary, derived from durable records rather than narration."""

from typing import Literal

from pydantic import Field

from ..contracts import ClosedModel

PROFILE = "adm-workflow-outcome/1"


class Publication(ClosedModel):
    objective_id: str
    receipt_id: str
    revision_id: str
    classification: str


class WorkflowOutcome(ClosedModel):
    profile: Literal["adm-workflow-outcome/1"] = PROFILE
    authority: Literal["service_records"] = "service_records"
    interaction_id: str
    model_id: str
    status: str
    stage: str
    code: str | None
    finding_authority: str
    checked_result_id: str | None
    publication: list[Publication] = Field(max_length=32)
    publication_count: int
    publication_complete: bool
    objectives: dict[str, int]
    dispatch: dict[str, int | bool | None]
    continuation: str
    automatic_retry: Literal[False] = False
    detail_url: str
    assurance: str


def summarize(key, value, work, task, dispatch):
    run = (task or {}).get("execution") or {}
    admissions = (value.get("teaching") or {}).get("admissions") or []
    pubs = [
        {
            "objective_id": a["objective_id"],
            "receipt_id": a["receipt_id"],
            "revision_id": a["accepted_revision"],
            "classification": a["classification"],
        }
        for a in admissions
        if a["status"] == "accepted" and a.get("accepted_revision")
    ]
    steps = run.get("steps", [])
    counts = {
        "total": len(steps),
        "accepted": sum(s["status"] == "accepted" for s in steps),
        "unresolved": sum(s["status"] == "unresolved" for s in steps),
        "unattempted": sum(s["status"] in {"prepared", "unattempted"} for s in steps),
    }
    diagnostic = value.get("failure_diagnostics") or {}
    code = value.get("failure_code")
    status = value["status"]
    authority = diagnostic.get("authority") or (
        "provider_proposed"
        if code in {"needs_evidence", "representation_revision_requested", "unsupported_representation"}
        else "service_records"
    )
    if dispatch.get("unknown", 0):
        continuation = "reconcile_unknown_dispatch"
    elif status == "needs_input":
        continuation = "answer_retained_clarification"
    elif status in {"succeeded", "completed"}:
        continuation = "none"
    elif status in {
        "failed",
        "partially_succeeded",
        "exhausted",
        "unsupported",
        "inconclusive",
        "cancelled",
        "interrupted",
        "expired",
    }:
        continuation = "review_unfinished_objectives_before_fresh_request"
    else:
        continuation = "read_current_work"
    return WorkflowOutcome(
        interaction_id=value["id"],
        model_id=key,
        status=status,
        stage=diagnostic.get("stage") or run.get("phase") or work["status"],
        code=code,
        finding_authority=authority,
        checked_result_id=value.get("result_id"),
        publication=pubs[:32],
        publication_count=len(pubs),
        publication_complete=len(pubs) <= 32,
        objectives=counts,
        dispatch=dispatch,
        continuation=continuation,
        detail_url=f"/api/v1/adms/{key}/interactions/{value['id']}",
        assurance="Only exact retained receipts establish publication. Examples check supplied cases, not source fidelity. Recalled requirements and caller-supplied judgments do not establish real-world satisfaction.",
    ).model_dump()


def provider_state(store, key, uid, *, complete):
    with store.db() as db:
        row = db.execute(
            "SELECT count(*), COALESCE(sum(status IN ('dispatched','succeeded','failed','outcome_unknown')),0), COALESCE(sum(status='outcome_unknown' OR json_extract(outcome,'$.status')='outcome_unknown'),0), COALESCE(sum(status IN ('ready','leased','dispatched')),0) FROM grants WHERE adm=? AND json_extract(body,'$.llm_root_id')=?",
            (key, uid),
        ).fetchone()
    return {
        "reserved_calls": row[0],
        "dispatched_or_finished": row[1],
        "unknown": row[2],
        "pending": row[3],
        "complete": complete,
    }
