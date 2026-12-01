"""Checked construction progress and separately attributed provider reports."""

from ..engine.acquisition import validate_contract
from ..engine.diagnostics import bounded
from ..providers.representation_issue import report as issue_report
from .diagnostics import learning_progress


def provider_report(summary, issue=None, task=None):
    return {
        "authority": "provider_report_not_verified",
        "summary": summary[:1024],
        "truncated": len(summary) > 1024,
        **({"representation_issue": issue_report(issue, task or {})} if issue is not None else {}),
    }


def stopped(episode, usage, code="no_progress", report=None):
    contract = validate_contract(episode["body"]["task"]["acquisition_contract"])
    required = set(contract["required_symbols"])
    declarations = (episode.get("draft") or {}).get("declarations", {})
    missing = sorted(required - declarations.keys())
    feedback = (episode.get("feedback") or [{}])[-1]
    history = episode.get("history") or []
    last = (history[-1].get("diagnostic") or {}) if history else {}
    report = report or last.get("provider_report")
    checked_error = bounded(last.get("error") or feedback.get("error"), limit=4096)
    return {
        "stage": "learning_construction",
        "authority": "provider_report"
        if code == "representation_revision_requested"
        else "local_construction_progress",
        "semantic_scope_verified": False,
        "checked_error_authority": "local_checker" if checked_error else None,
        "code": code,
        "scope": "representation",
        "calls_used": usage["calls"],
        "calls_limit": episode["body"]["limits"]["max_calls"],
        "no_progress_attempts": episode["no_progress"],
        "no_progress_limit": episode["body"]["limits"]["no_progress_attempts"],
        **learning_progress(episode),
        "missing_symbols": missing[:16],
        "missing_symbols_complete": len(missing) <= 16,
        "helper_scope": {
            "policy": "explicit_names" if contract["allowed_helpers"] is not None else "bounded_exploration",
            "permitted_count": len(contract["allowed_helpers"])
            if contract["allowed_helpers"] is not None
            else None,
            "constructed_count": len(set(declarations) - required),
            "declaration_limit": contract["max_declarations"],
        },
        "checked_error": checked_error,
        **({"provider_report": report} if report else {}),
        "next_action": "review_construction_and_representation",
        "automatic_replanning": False,
        "message": (
            "The provider requested a revised construction representation. "
            if code == "representation_revision_requested"
            else "Learning stopped because the checked draft made no further progress. "
        )
        + (
            "Review the checked errors, component interfaces and permitted helpers. "
            "When reported, inspect the affected interface, source condition and missing distinction. "
            "Literal reference matches do not verify the provider's semantic diagnosis. "
            "If the interface or helper scope needs to change, prepare a fresh request; "
            "the existing contract and private draft remain unchanged. "
            "This does not establish missing source evidence or an unsupported algebraic capability. "
            "No private draft was published and no automatic retry was started."
        ),
    }
