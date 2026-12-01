"""Submission/recovery semantics independent of any provider or domain."""

import copy
import unittest
from uuid import uuid4

import test_binding as binding
from awm_adm_plugin.client import Problem
from awm_adm_plugin.connector import Connector
from awm_adm_plugin.work import preparation_assessment, workflow_outcome


class WorkService(binding.Service):
    def __init__(self):
        super().__init__()
        self.messages = {}
        self.enabled = True
        self.lose_submit = False
        self.refuse = False
        self.post_count = 0

    def system(self):
        return {**super().system(), "connection_ready": self.enabled}

    def submit(self, model, channel, body, revision):
        self.post_count += 1
        key = (model, body["idempotency_key"])
        if key not in self.messages:
            if self.refuse or revision != self.models[model]["revision_id"]:
                raise Problem("stale_context", "changed")
            self.messages[key] = {
                "id": str(uuid4()),
                "idempotency_key": body["idempotency_key"],
                "channel": channel,
                "status": "running",
                "reply": None,
                "outcome": None,
                "body": body,
            }
        value = self.messages[key]
        if value["body"] != body:
            raise Problem("conflict", "different input")
        if self.lose_submit:
            self.lose_submit = False
            raise Problem("service_unavailable", "lost response")
        return copy.deepcopy(value)

    def interaction(self, model, key, *, cancel=False):
        for (m, _), v in self.messages.items():
            if m == model and v["id"] == key:
                if cancel:
                    v["status"] = "cancelled"
                return copy.deepcopy(v)
        raise Problem("not_found", "missing")

    def request_record(self, *args):
        raise Problem("not_found", "not in fixture")

    def knowledge(self, model, query, after, revision):
        return {"revision_id": revision, "items": [], "next_cursor": None, "total": 0}


class WorkTests(unittest.TestCase):
    def setUp(self):
        binding.BindingTests.setUp(self)
        self.service = WorkService()
        self.c = Connector(self.service, self.journal)
        self.path = str(self.project)
        self.c.project(self.path)

    def test_additive_workflow_outcome_cannot_grant_retry_or_break_legacy_reads(self):
        self.assertEqual(workflow_outcome(None), (None, None))
        data = {
            "profile": "adm-workflow-outcome/1",
            "authority": "service_records",
            "automatic_retry": False,
            "publication": [],
            "status": "partially_succeeded",
            "future_detail": True,
        }
        self.assertEqual(workflow_outcome(data), (data, None))
        self.assertEqual(workflow_outcome({**data, "automatic_retry": True}), (None, "invalid_format"))
        first = self.c.teach(self.path, text="Retain this rule", operation="workflow")
        self.assertIsNone(first["workflow_outcome"])
        item = next(iter(self.service.messages.values()))
        item["workflow_outcome"] = data
        self.assertEqual(self.c.work(self.path, work_id=first["work_id"])["workflow_outcome"], data)
        self.assertEqual(self.service.post_count, 1)

    def test_preparation_assessment_survives_polling_and_journal_reopen_without_retry(self):
        first = self.c.teach(self.path, text="Keep this bounded decision", operation="assessment")
        self.assertIsNone(first["preparation_assessment"])
        self.assertIsNone(first["preparation_assessment_omitted"])
        assessment = {
            "profile": "awm-adm-preparation-assessment/1",
            "kind": "representation_unresolved",
            "classification_authority": "provider_proposed",
            "question": None,
            "missing_information": [],
            "unsupported_capabilities": [{"kind": "resource_limit", "input_ids": ["turn"]}],
            "capacity_assessment": {
                "profile": "adm-capacity-assessment/1",
                "status": "capacity_exceeded_not_established",
                "authority": "local_structural_check",
                "checked_capacity": {"validation_work_lower_bound": 50, "available_validation_work": 100},
                "semantic_scope_verified": False,
                "full_validation_required": True,
                "automatic_retry": False,
            },
        }
        message = next(iter(self.service.messages.values()))
        message.update(status="unsupported", preparation_assessment=assessment)
        count = self.service.post_count
        value = self.c.work(self.path, work_id="assessment")
        self.assertEqual(value["state"], "unsupported")
        self.assertEqual(value["preparation_assessment"], assessment)
        self.assertIsNone(value["checked_outcome"])
        self.assertIsNone(value["preparation_assessment_omitted"])
        # Projection data cannot mutate the retained service result or journal.
        value["preparation_assessment"]["capacity_assessment"]["authority"] = "changed-by-reader"
        reopened = Connector(self.service, self.journal).work(self.path, work_id="assessment")
        self.assertEqual(reopened["preparation_assessment"], assessment)
        self.assertEqual(self.service.post_count, count)

    def test_assessment_projection_is_bounded_and_explicit_about_omissions(self):
        valid = {
            "profile": "awm-adm-preparation-assessment/1",
            "kind": "ready",
            "classification_authority": "provider_proposed",
            "missing_information": [],
            "unsupported_capabilities": [],
            "question": None,
        }
        self.assertEqual(preparation_assessment(None), (None, None))
        self.assertEqual(preparation_assessment(valid), (valid, None))
        invalid = [
            "arbitrary",
            {**valid, "kind": []},
            {**valid, "profile": "future"},
            {**valid, "classification_authority": "proof"},
            {**valid, "extra": float("nan")},
        ]
        for value in invalid:
            with self.subTest(value=value):
                self.assertEqual(preparation_assessment(value), (None, "invalid_format"))
        oversized = {**valid, "question": "知" * 23000}
        self.assertEqual(preparation_assessment(oversized), (None, "size_limit"))
        self.c.teach(self.path, text="Bounded scope", operation="oversized")
        next(iter(self.service.messages.values())).update(
            status="unsupported", preparation_assessment=oversized
        )
        result = self.c.work(self.path, work_id="oversized")
        self.assertEqual(result["state"], "unsupported")
        self.assertIsNone(result["preparation_assessment"])
        self.assertEqual(result["preparation_assessment_omitted"], "size_limit")
        self.assertEqual(self.service.post_count, 1)

    # Binding scenarios are already tested by BindingTests, whose fixture is deliberately reused.
    def test_change_page_is_read_only_and_bound_to_retained_publication(self):
        self.c.teach(self.path, text="Keep this rule", operation="one")
        message = next(iter(self.service.messages.values()))
        receipt, before, after = str(uuid4()), str(uuid4()), str(uuid4())
        message.update(
            status="succeeded",
            teaching={
                "admissions": [
                    {
                        "receipt_id": receipt,
                        "classification": "accepted",
                        "decision_revision": before,
                        "accepted_revision": after,
                    }
                ]
            },
        )
        self.c.work(self.path, work_id="one")
        count = self.service.post_count
        seen = []

        def changes(model, identifier, cursor):
            seen.append(cursor)
            return {
                "adm_id": model,
                "receipt_id": identifier,
                "before_revision": before,
                "after_revision": after,
                "items": [],
                "total": 101,
                "complete": bool(cursor),
                "next_cursor": None if cursor else "next",
            }

        self.service.changes = changes
        page = self.c.work(self.path, work_id="one", change_receipt=receipt)
        self.assertFalse(page["changes"]["complete"])
        self.assertTrue(
            self.c.work(self.path, work_id="one", change_receipt=receipt, change_cursor="next")["changes"][
                "complete"
            ]
        )
        self.assertEqual(seen, [None, "next"])
        self.assertEqual(self.service.post_count, count)
        with self.assertRaises(Problem):
            self.c.work(self.path, work_id="one", change_receipt=str(uuid4()))

    def test_recovery_after_lost_reply_and_revision_change_is_one_service_message(self):
        self.service.lose_submit = True
        with self.assertRaises(Problem):
            self.c.teach(self.path, text="Keep the rule", operation="one")
        for m in self.service.models.values():
            m["revision_id"] = str(uuid4())
        resumed = self.c.work(self.path, work_id="one")
        self.assertEqual(resumed["state"], "running")
        self.assertEqual(len(self.service.messages), 1)
        self.c.teach(self.path, text="Keep the rule", operation="one")
        self.assertEqual(self.service.post_count, 2)
        with self.assertRaises(Problem):
            self.c.teach(self.path, text="Different", operation="one")
        self.assertEqual(len(self.service.messages), 1)

    def test_clarification_is_bound_to_the_same_project_and_channel(self):
        first = self.c.teach(self.path, text="Keep a capacity limit", operation="first")
        next(iter(self.service.messages.values())).update(status="needs_input", reply="Which capacity?")
        self.assertEqual(self.c.work(self.path, work_id="first")["summary"], "Which capacity?")
        self.c.teach(self.path, text="The batch capacity.", operation="reply", reply_to="first")
        self.assertEqual(list(self.service.messages.values())[1]["body"]["reply_to"], first["interaction_id"])
        with self.assertRaises(Problem):
            self.c.ask(self.path, text="What?", operation="wrong", reply_to="first")
        self.assertEqual(len(self.service.messages), 2)

    def test_disabled_connection_starts_no_work_and_known_stale_refusal_never_retries(self):
        self.service.enabled = False
        with self.assertRaises(Problem):
            self.c.ask(self.path, text="What?", operation="disabled")
        self.assertEqual(self.c.work(self.path)["total"], 0)
        self.service.enabled = True
        self.service.refuse = True
        with self.assertRaises(Problem):
            self.c.ask(self.path, text="What?", operation="stale")
        self.service.refuse = False
        self.assertEqual(self.c.work(self.path, work_id="stale")["state"], "not_submitted")
        self.assertEqual(self.service.post_count, 1)

    def test_source_child_diagnostics_survive_work_reads_without_resubmission(self):
        self.c.teach(self.path, text="Keep supplied observations", operation="source")
        failure = {
            "stage": "source_processing",
            "code": "source_processing_failed",
            "complete": True,
            "items": [
                {
                    "diagnostic": {
                        "code": "provider_timeout",
                        "job_id": "retained-job",
                        "provider_failure": {"unresolved": True, "calls": 1},
                    }
                }
            ],
        }
        next(iter(self.service.messages.values())).update(
            status="failed",
            failure_code="source_processing_failed",
            failure_diagnostics=failure,
            reply="Extraction timed out. Language setup was skipped.",
        )
        value = self.c.work(self.path, work_id="source")
        self.assertEqual(value["failure_diagnostics"], failure)
        self.assertEqual(value["failure_code"], "source_processing_failed")
        self.assertEqual(self.service.post_count, 1)

    def test_learning_attempt_exhaustion_retains_progress_without_retry(self):
        self.c.teach(self.path, text="Construct the scoped model", operation="attempts")
        diagnostic = {
            "stage": "learning",
            "code": "learning_failed",
            "complete": True,
            "items": [
                {
                    "reason": "learning_call_limit_reached",
                    "diagnostic": {
                        "code": "learning_call_limit_reached",
                        "resource": "calls",
                        "used": 2,
                        "limit": 2,
                        "calls_used": 2,
                        "calls_limit": 2,
                        "required_definitions": 10,
                        "constructed_definitions": 5,
                        "missing_definitions": 5,
                        "provider_call_dispatched": False,
                    },
                }
            ],
        }
        next(iter(self.service.messages.values())).update(
            status="failed",
            failure_code="learning_call_limit_reached",
            failure_diagnostics=diagnostic,
            reply="Learning stopped after 2 of 2 calls; 5 of 10 definitions remain unfinished.",
        )
        for _ in range(2):
            value = self.c.work(self.path, work_id="attempts")
            self.assertEqual(value["failure_code"], "learning_call_limit_reached")
            self.assertEqual(value["failure_diagnostics"], diagnostic)
            self.assertIn("5 of 10", value["summary"])
        self.assertEqual(self.service.post_count, 1)

    def test_learning_capacity_diagnostics_survive_without_a_new_submission(self):
        self.c.teach(self.path, text="Save the adopted rule", operation="capacity")
        diagnostic = {
            "stage": "learning",
            "code": "learning_failed",
            "complete": True,
            "items": [
                {
                    "objective_id": "objective-one",
                    "episode_id": "episode-one",
                    "reason": "invalid_limits",
                    "diagnostic": {
                        "code": "input_capacity_exceeded",
                        "required_input_reservation": 128001,
                        "available_input_reservation": 128000,
                        "provider_call_dispatched": False,
                    },
                }
            ],
        }
        next(iter(self.service.messages.values())).update(
            status="failed",
            failure_code="invalid_limits",
            failure_diagnostics=diagnostic,
            reply="The request exceeds the configured input capacity. This call was not sent.",
        )
        for _ in range(2):
            value = self.c.work(self.path, work_id="capacity")
            self.assertEqual(value["failure_diagnostics"], diagnostic)
            self.assertEqual(value["failure_code"], "invalid_limits")
        self.assertEqual(self.service.post_count, 1)

    def test_representation_diagnostics_preserve_authority_without_retry(self):
        cases = [
            ("representation_capacity_exceeded", "local_structural_check"),
            ("representation_revision_requested", "provider_report"),
            ("no_progress", "local_construction_progress"),
        ]
        for index, (code, authority) in enumerate(cases):
            with self.subTest(code=code):
                operation = f"scope-{index}"
                self.c.teach(self.path, text="Retain the supplied scoped observation", operation=operation)
                diagnostic = {
                    "code": code,
                    "authority": authority,
                    "semantic_scope_verified": False,
                    "automatic_replanning": False,
                    "checked_error": None,
                    "checked_capacity": {"input_assignments_lower_bound": 200000000, "count_exact": True}
                    if authority == "local_structural_check"
                    else None,
                    "provider_report": {
                        "authority": "provider_report_not_verified",
                        "summary": "Review domain scope",
                    }
                    if authority == "provider_report"
                    else None,
                }
                message = list(self.service.messages.values())[-1]
                message.update(status="failed", failure_code=code, failure_diagnostics=diagnostic)
                for _ in range(2):
                    value = self.c.work(self.path, work_id=operation)
                    self.assertEqual(value["failure_code"], code)
                    self.assertEqual(value["failure_diagnostics"], diagnostic)
                self.assertEqual(self.service.post_count, index + 1)

    def test_local_admission_budget_diagnostics_preserve_partial_success(self):
        self.c.teach(self.path, text="Save the scoped observations", operation="admission-cost")
        diagnostic = {
            "code": "resource_exhausted",
            "stage": "admission",
            "phase": "exhaustive_validation",
            "authority": "local_checker",
            "symbol": "sample.check",
            "symbol_inputs_completed": 12,
            "budget": {
                "work": 1001,
                "work_limit": 1000,
                "elapsed_ms": 3,
                "time_limit_ms": 10000,
                "exhausted": ["work"],
            },
            "provider_report": None,
            "automatic_retry": False,
        }
        admissions = [
            {"classification": "accepted", "receipt_id": "first", "accepted_revision": str(uuid4())},
            {
                "classification": "unresolved",
                "status": "inconclusive",
                "receipt_id": "second",
                "diagnostic": diagnostic,
            },
        ]
        next(iter(self.service.messages.values())).update(
            status="failed",
            failure_code="resource_exhausted",
            failure_diagnostics=diagnostic,
            teaching={"admissions": admissions},
        )
        for _ in range(2):
            value = self.c.work(self.path, work_id="admission-cost")
            self.assertEqual(value["failure_code"], "resource_exhausted")
            self.assertEqual(value["failure_diagnostics"], diagnostic)
            self.assertEqual(value["admissions"], admissions)
        self.assertEqual(self.service.post_count, 1)

    def test_internal_repair_stop_is_retained_without_evidence_request_or_retry(self):
        self.c.teach(self.path, text="Save the scoped rules", operation="repair")
        diagnostic = {
            "stage": "learning",
            "code": "learning_failed",
            "complete": True,
            "items": [
                {
                    "reason": "repair_context_requested",
                    "diagnostic": {
                        "code": "repair_context_requested",
                        "scope": "internal_repair_context",
                        "provider_reported": True,
                        "provider_call_dispatched": True,
                        "message": "The provider requested internal repair information, not additional source evidence.",
                    },
                }
            ],
        }
        next(iter(self.service.messages.values())).update(
            status="failed",
            failure_code="repair_context_requested",
            failure_diagnostics=diagnostic,
            reply="The learning provider requested internal repair information. No automatic retry was started.",
        )
        for _ in range(2):
            value = self.c.work(self.path, work_id="repair")
            self.assertEqual(value["failure_code"], "repair_context_requested")
            self.assertEqual(value["failure_diagnostics"], diagnostic)
        self.assertEqual(self.service.post_count, 1)

    def test_checked_outcome_survives_explanation_failure_and_later_revision(self):
        self.c.ask(self.path, text="May it run?", operation="question")
        model = next(iter(self.service.models.values()))
        model.update(theory_version="sha256:one", support_root="sha256:support")
        message = next(iter(self.service.messages.values()))
        message.update(
            status="succeeded",
            outcome_text="Model answer: Yes",
            explanation=None,
            outcome={
                "status": "succeeded",
                "values": {"value": True},
                "binding": {"theory_root": "sha256:one", "support_root": "sha256:support", "policy_epoch": 0},
            },
        )
        value = self.c.work(self.path, work_id="question")
        self.assertTrue(value["checked_outcome"]["values"]["value"])
        self.assertIsNone(value["outcome_matches_current_model"])
        model["policy_epoch"] = 1
        self.assertFalse(self.c.work(self.path, work_id="question")["outcome_matches_current_model"])
        self.assertEqual(self.service.post_count, 1)

    def test_new_identity_allows_intentional_repeated_text_and_cancel_keeps_accepted_refs(self):
        self.c.teach(self.path, text="Keep the rule", operation="one")
        self.c.teach(self.path, text="Keep the rule", operation="two")
        message = next(iter(self.service.messages.values()))
        message["teaching"] = {
            "admissions": [
                {
                    "classification": "accepted",
                    "receipt_id": "receipt",
                    "accepted_revision": str(uuid4()),
                    "effects": {"added": ["rule"]},
                }
            ]
        }
        value = self.c.work(self.path, work_id="one", cancel=True)
        self.assertEqual(value["state"], "cancelled")
        self.assertEqual(len(value["admissions"]), 1)
        self.assertEqual(len(self.service.messages), 2)
        history = self.c.work(self.path)
        self.assertEqual(len(history["items"][0]["accepted_references"]), 1)


if __name__ == "__main__":
    unittest.main()
