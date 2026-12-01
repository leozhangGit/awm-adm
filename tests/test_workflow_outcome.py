"""Deterministic outcomes preserve partial publication and dispatch uncertainty."""

import pytest

from awm_adm.interaction.outcomes import summarize


@pytest.mark.parametrize(
    "status,code,next_action",
    [
        ("needs_input", None, "answer_retained_clarification"),
        ("failed", "task_case_mismatch", "review_unfinished_objectives_before_fresh_request"),
        ("inconclusive", "resource_exhausted", "review_unfinished_objectives_before_fresh_request"),
        ("unsupported", "unsupported_representation", "review_unfinished_objectives_before_fresh_request"),
        (
            "partially_succeeded",
            "representation_revision_requested",
            "review_unfinished_objectives_before_fresh_request",
        ),
        ("completed", None, "none"),
        ("running", None, "read_current_work"),
    ],
)
def test_statuses_do_not_infer_success_or_authority_from_provider_prose(status, code, next_action):
    v = {
        "id": "work",
        "status": status,
        "failure_code": code,
        "explanation": "Everything passed",
        "result_id": "checked-result",
        "teaching": {
            "admissions": [
                {
                    "status": "accepted",
                    "objective_id": "one",
                    "receipt_id": "receipt",
                    "accepted_revision": "revision",
                    "classification": "accepted",
                }
            ]
        },
    }
    task = {
        "execution": {
            "phase": "children",
            "steps": [{"status": "accepted"}, {"status": "unresolved"}, {"status": "prepared"}],
        }
    }
    dispatch = {"unknown": 0, "complete": True}
    result = summarize("model", v, {"status": "running"}, task, dispatch)
    assert result["continuation"] == next_action
    assert result["publication_count"] == 1 and result["objectives"] == {
        "total": 3,
        "accepted": 1,
        "unresolved": 1,
        "unattempted": 1,
    }
    assert result["checked_result_id"] == "checked-result" and result["automatic_retry"] is False
    assert (
        summarize("model", v, {"status": "running"}, task, {"unknown": 1})["continuation"]
        == "reconcile_unknown_dispatch"
    )


def test_objective_summary_is_bounded_without_claiming_complete_publication():
    v = {
        "id": "work",
        "status": "partially_succeeded",
        "teaching": {
            "admissions": [
                {
                    "status": "accepted",
                    "objective_id": str(i),
                    "receipt_id": str(i),
                    "accepted_revision": str(i),
                    "classification": "accepted",
                }
                for i in range(40)
            ]
        },
    }
    result = summarize("model", v, {"status": "running"}, None, {"complete": False})
    assert (
        len(result["publication"]) == 32
        and result["publication_count"] == 40
        and not result["publication_complete"]
    )
    assert result["dispatch"]["complete"] is False
