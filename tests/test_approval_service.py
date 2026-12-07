"""Authenticated inbox over real domain services, with no provider execution."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import threading
import unittest
from unittest.mock import patch

from aetheros.approvals.adapters import (
    GitHubApprovalAdapter, TestApprovalAdapter, WorkspaceApprovalAdapter,
)
from aetheros.approvals.credentials import ApprovalCredentials
from aetheros.approvals.models import ApprovalError
from aetheros.approvals.service import ApprovalInbox, CATALOG_STREAM
from aetheros.capabilities import CapabilityRegistry
from aetheros.delivery.artifacts import DeliveryArtifactStore
from aetheros.effects import EffectCoordinator, EffectStatus
from aetheros.ledger import SQLiteEventStore
from aetheros.ledger.models import canonical_json, utc_timestamp
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionUnknown, TaskOrchestrator
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
import aetheros.ledger.store as ledger_module
import test_github_delivery as delivery_fixture
import test_test_execution as testing_fixture


class ApprovalInboxTests(unittest.TestCase):
    def setUp(self):
        self.fixture = delivery_fixture.GitHubDeliveryWorkflowTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root, self.store, self.tasks = self.fixture.root, self.fixture.store, self.fixture.tasks
        self.workspace = self.fixture.fixture.workspace
        self.client = testing_fixture.FileClient(self.workspace)
        self.capabilities = CapabilityRegistry()
        manifest = self.workspace.manifest
        request = ApprovalRequest("capability", "owner", "sha256:" + manifest.digest)
        self.capabilities.review(manifest, approval=decide(
            request, actor_id="owner", action_digest=request.action_digest, approve=True,
        ))
        self.capabilities.pin(self.client.session_id, manifest)
        self.editor = WorkspaceTaskService(
            self.tasks, self.client, self.capabilities, review_store=self.fixture.fixture.reviews,
        )
        self.tasks.create_task(user_id="owner", goal="PRIVATE_APPROVAL_GOAL",
                               harness=self.fixture.harness, task_id="approval-edit")
        self.edit = self.editor.prepare(
            "approval-edit", harness=self.fixture.harness, path="example.py",
            replacement="def add(a, b):\n    return a + b + 0\n",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        self.test = self.fixture.fixture.prepare()
        self.delivery = self.fixture.prepare()
        self.credentials = ApprovalCredentials(
            self.store, DeliveryArtifactStore(self.root / "approval-credentials"),
        )
        self.grant = self.credentials.issue("owner")
        self.principal = self.credentials.authenticate(self.grant.token)
        self.other_grant = self.credentials.issue("other")
        self.other = self.credentials.authenticate(self.other_grant.token)
        self.artifacts = DeliveryArtifactStore(self.root / "approval-reviews")
        self.adapters = {
            "edit": WorkspaceApprovalAdapter(self.editor),
            "tests": TestApprovalAdapter(self.fixture.tests),
            "delivery": GitHubApprovalAdapter(self.fixture.service),
        }
        self.inbox = ApprovalInbox(self.store, self.credentials, self.artifacts, self.adapters)
        self.references = {"edit": "approval-edit", "tests": self.test.run_id,
                           "delivery": self.delivery.run_id}
        self.ids = {key: self.inbox.register(key, value) for key, value in self.references.items()}

    def decide(self, key, decision="approved", **overrides):
        view = self.inbox.get_review(self.principal, self.ids[key])
        payload = {name: view[name] for name in ("request_id", "action_digest", "review_digest")}
        payload.update({"decision": decision, **overrides})
        return self.inbox.record_decision(self.principal, self.ids[key], **payload)

    def original_decision(self, key):
        if key == "edit":
            return [event for event in self.store.verify_stream("task:approval-edit")
                    if event.event_type == "workspace.approval_decided"]
        service, proposal = ((self.fixture.tests, self.test) if key == "tests"
                             else (self.fixture.service, self.delivery))
        return service.decision(proposal.run_id)

    def test_three_real_review_types_show_complete_private_details_without_effects(self):
        calls_before = len(self.fixture.remote.calls)
        backend_calls = list(self.fixture.fixture.backend.calls)
        with patch.object(self.client, "invoke", side_effect=AssertionError("no worker")):
            views = self.inbox.list_reviews(self.principal)
        self.assertEqual({view["kind"] for view in views}, {"workspace", "test", "github"})
        self.assertTrue(all(view["status"] == "pending" for view in views))
        self.assertTrue(all(item["details"] == {} for item in views))
        view = {item["kind"]: self.inbox.get_review(self.principal, item["review_id"])
                for item in views}
        self.assertIn("return a + b + 0", view["workspace"]["details"]["diff"])
        self.assertEqual(view["workspace"]["details"]["goal"], "PRIVATE_APPROVAL_GOAL")
        self.assertEqual(view["test"]["details"]["command_id"], "python-unittest")
        self.assertEqual(view["test"]["details"]["backend_digest"], self.test.backend_digest)
        self.assertEqual(view["test"]["details"]["snapshot_digest"], self.test.snapshot.digest)
        self.assertEqual(view["github"]["details"]["plan"]["body"], self.delivery.plan.body)
        self.assertEqual(view["github"]["details"]["source"]["test_evidence_digest"],
                         self.delivery.action.arguments["source"]["test_evidence_digest"])
        self.assertIn("return a + b", view["github"]["details"]["diff"])
        self.assertEqual(len(self.fixture.remote.calls), calls_before)
        self.assertEqual(self.fixture.remote.mutation_count, 0)
        self.assertEqual(self.fixture.fixture.backend.calls, backend_calls)
        public = canonical_json([event.payload for stream in (
            CATALOG_STREAM, *(self.inbox.stream_id(value) for value in self.ids.values()),
        ) for event in self.store.verify_stream(stream)])
        for private in ("PRIVATE_APPROVAL_GOAL", "PRIVATE_PR_TEXT_SENTINEL", "return a + b",
                        self.grant.token):
            self.assertNotIn(private, public)

    def test_list_reads_catalog_once_and_does_not_open_private_review_artifacts(self):
        with patch.object(self.inbox, "_catalog", wraps=self.inbox._catalog) as catalog:
            with patch.object(self.artifacts, "load", side_effect=AssertionError("private review read")):
                views = self.inbox.list_reviews(self.principal)
        self.assertEqual(catalog.call_count, 1)
        self.assertEqual(len(views), 3)
        self.assertTrue(all(item["details"] == {} and not item["availability_checked"] for item in views))
        self.assertNotIn("example.py", canonical_json(views))

    def test_historical_receipt_requires_its_original_credential_admission(self):
        self.decide("tests")
        replacement = self.credentials.issue("owner")
        principal = self.credentials.authenticate(replacement.token)
        self.store._connection.execute("DELETE FROM ledger_events WHERE stream_id = ?",
                                       (self.principal.stream_id,))
        with self.assertRaises(ApprovalError) as caught:
            self.inbox.get_review(principal, self.ids["tests"])
        self.assertEqual(caught.exception.code, "review_integrity_error")

    def test_later_credential_revocation_preserves_the_authenticated_decision(self):
        first = self.decide("tests")
        self.credentials.revoke(self.grant.credential_id)
        replacement = self.credentials.issue("owner")
        principal = self.credentials.authenticate(replacement.token)
        view = self.inbox.get_review(principal, self.ids["tests"])
        self.assertEqual(first["receipt"], view["receipt"])
        self.assertEqual(view["status"], "approved")

    def test_historical_receipt_timestamp_must_fit_the_original_credential_window(self):
        first = self.decide("tests")
        admission = self.store.verify_stream(self.principal.stream_id)[0].payload
        stream = self.inbox.stream_id(self.ids["tests"])
        for timestamp in (datetime.fromisoformat(admission["issued_at"]) - timedelta(seconds=1),
                          self.grant.expires_at):
            with self.subTest(timestamp=timestamp):
                self.store._connection.execute(
                    "DELETE FROM ledger_events WHERE stream_id = ? AND sequence = 2", (stream,),
                )
                self.store.append(stream_id=stream, event_type="approval.authenticated_decision",
                                  actor_id="owner", payload={**first["receipt"],
                                                             "decided_at": utc_timestamp(timestamp)})
                with self.assertRaises(ApprovalError) as caught:
                    self.inbox.get_review(self.principal, self.ids["tests"])
                self.assertEqual(caught.exception.code, "review_integrity_error")

    def test_owner_is_checked_before_private_artifact_load(self):
        with patch.object(self.artifacts, "load", side_effect=AssertionError("private read")):
            for review_id in self.ids.values():
                with self.subTest(review=review_id), self.assertRaises(ApprovalError) as caught:
                    self.inbox.get_review(self.other, review_id)
                self.assertEqual(caught.exception.status_code, 404)
            self.assertEqual(self.inbox.list_reviews(self.other), [])

    def test_untrusted_or_forged_principal_never_reads_a_review(self):
        for principal in (None, {}, replace(self.principal, owner_id="other"),
                          replace(self.principal, stream_head="f" * 64)):
            with self.subTest(principal=principal), self.assertRaises(ApprovalError) as caught:
                self.inbox.get_review(principal, self.ids["edit"])
            self.assertEqual(caught.exception.status_code, 401)

    def test_exact_request_action_and_view_digest_are_required(self):
        for field, invalid in (("request_id", "different"), ("action_digest", "sha256:" + "f" * 64),
                               ("review_digest", "f" * 64), ("review_digest", True)):
            with self.subTest(field=field, invalid=invalid), self.assertRaises(ApprovalError) as caught:
                self.decide("tests", **{field: invalid})
            self.assertEqual(caught.exception.code, "review_binding_mismatch")
        self.assertIsNone(self.original_decision("tests"))
        self.assertEqual(len(self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))), 1)

    def test_all_three_decisions_are_atomic_authenticated_records_without_execution(self):
        calls_before, backend_before = len(self.fixture.remote.calls), len(self.fixture.fixture.backend.calls)
        with patch.object(self.client, "invoke", side_effect=AssertionError("no worker")):
            for key, proposal in (("edit", self.edit), ("tests", self.test),
                                  ("delivery", self.delivery)):
                with self.subTest(kind=key):
                    result = self.decide(key)
                    self.assertEqual(result["status"], "approved")
                    receipt = result["receipt"]
                    self.assertEqual(receipt["credential_id"], self.grant.credential_id)
                    self.assertEqual(receipt["owner_id"], "owner")
                    self.assertEqual(len(receipt["source_events"]), 1)
                    self.assertTrue(self.original_decision(key))
                    effect = EffectCoordinator(self.store).get(
                        proposal.action.stream_id, proposal.action.effect_id,
                    )
                    self.assertEqual(effect.status, EffectStatus.INTENT_RECORDED)
        self.assertEqual(len(self.fixture.remote.calls), calls_before)
        self.assertEqual(len(self.fixture.fixture.backend.calls), backend_before)
        self.assertEqual(self.fixture.remote.mutation_count, 0)

    def test_denial_is_final_but_does_not_claim_or_fake_execution_completion(self):
        result = self.decide("edit", "denied")
        self.assertEqual(result["status"], "denied")
        self.assertEqual(self.tasks.get_task("approval-edit").state.value, "waiting_approval")
        self.assertEqual(self.inbox.get_review(self.principal, self.ids["edit"])["status"], "denied")
        with self.assertRaises(ApprovalError) as caught:
            self.decide("edit", "approved")
        self.assertEqual(caught.exception.code, "decision_conflict")

    def test_same_decision_returns_the_original_receipt_without_new_events(self):
        first = self.decide("delivery")
        before = self.store.verify_stream(self.inbox.stream_id(self.ids["delivery"]))
        second = self.decide("delivery")
        self.assertEqual(first["receipt"], second["receipt"])
        self.assertEqual(before, self.store.verify_stream(self.inbox.stream_id(self.ids["delivery"])))
        self.assertEqual(self.fixture.remote.mutation_count, 0)

    def test_existing_host_decision_cannot_acquire_authenticated_provenance(self):
        self.fixture.tests.record_decision(self.test, self.fixture.approve(self.test))
        self.assertEqual(self.inbox.get_review(self.principal, self.ids["tests"])["status"],
                         "unavailable")
        with self.assertRaises(ApprovalError) as caught:
            self.decide("tests")
        self.assertEqual(caught.exception.code, "review_already_decided")
        self.assertEqual(len(self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))), 1)

    def test_terminal_or_unknown_original_run_cannot_be_adopted_or_replayed(self):
        self.fixture.fixture.backend.lose_ack = True
        with self.assertRaises(TaskExecutionUnknown):
            self.fixture.tests.execute(self.test, self.fixture.approve(self.test))
        before = len(self.fixture.fixture.backend.calls)
        with self.assertRaises(ApprovalError):
            self.decide("tests")
        self.assertEqual(len(self.fixture.fixture.backend.calls), before)
        self.assertEqual(len(self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))), 1)

    def test_authenticated_decision_readback_after_execution_does_not_reexecute(self):
        first = self.decide("tests")
        self.fixture.tests.execute(self.test, self.fixture.approve(self.test))
        before = len(self.fixture.fixture.backend.calls)
        second = self.decide("tests")
        self.assertEqual(first["receipt"], second["receipt"])
        self.assertEqual(len(self.fixture.fixture.backend.calls), before)

    def test_failed_authentication_audit_insert_rolls_back_original_domain_decision(self):
        original = ledger_module.build_event

        def fail_audit(**kwargs):
            if kwargs["event_type"] == "approval.authenticated_decision":
                raise RuntimeError("PRIVATE_FAILURE_SENTINEL")
            return original(**kwargs)

        with patch.object(ledger_module, "build_event", side_effect=fail_audit):
            with self.assertRaises(ApprovalError) as caught:
                self.decide("tests")
        self.assertEqual(str(caught.exception), "review_unavailable")
        self.assertIsNone(self.original_decision("tests"))
        self.assertEqual(len(self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))), 1)

    def test_competing_approve_and_deny_commit_exactly_one_original_and_one_receipt(self):
        adapter = self.adapters["tests"]
        original = adapter.plan_decision
        barrier = threading.Barrier(2)

        def synchronized(snapshot, approval):
            result = original(snapshot, approval)
            barrier.wait(timeout=5)
            return result

        def submit(value):
            try:
                return self.decide("tests", value)["status"]
            except ApprovalError as error:
                return error.code

        with patch.object(adapter, "plan_decision", side_effect=synchronized):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(submit, ("approved", "denied")))
        self.assertEqual(sum(value in {"approved", "denied"} for value in results), 1)
        self.assertIn("review_changed", results)
        events = self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))
        self.assertEqual(len(events), 2)
        self.assertEqual(self.original_decision("tests").status.value, events[-1].payload["decision"])

    def test_revocation_between_validation_and_commit_prevents_both_decisions(self):
        original = self.store.append_batch
        fired = False

        def revoke_first(events, **kwargs):
            nonlocal fired
            if not fired and any(event.event_type == "approval.authenticated_decision" for event in events):
                fired = True
                self.credentials.revoke(self.grant.credential_id)
            return original(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=revoke_first):
            with self.assertRaises(ApprovalError) as caught:
                self.decide("tests")
        self.assertEqual(caught.exception.status_code, 401)
        self.assertIsNone(self.original_decision("tests"))
        self.assertEqual(len(self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))), 1)

    def test_expired_review_is_not_approvable_even_with_a_valid_credential(self):
        self.credentials._clock = lambda: datetime.now(timezone.utc) + timedelta(minutes=6)
        self.assertEqual(self.inbox.get_review(self.principal, self.ids["tests"])["status"], "expired")
        with self.assertRaises(ApprovalError) as caught:
            self.decide("tests")
        self.assertEqual(caught.exception.code, "review_expired")
        self.assertIsNone(self.original_decision("tests"))

    def test_expiry_rechecked_inside_atomic_commit_after_waiting(self):
        original = self.store.append_batch

        def expire_first(events, **kwargs):
            if any(event.event_type == "approval.authenticated_decision" for event in events):
                self.credentials._clock = lambda: self.test.action.expires_at + timedelta(seconds=1)
            return original(events, **kwargs)

        with patch.object(self.store, "append_batch", side_effect=expire_first):
            with self.assertRaises(ApprovalError) as caught:
                self.decide("tests")
        self.assertEqual(caught.exception.code, "review_expired")
        self.assertIsNone(self.original_decision("tests"))
        self.assertEqual(len(self.store.verify_stream(self.inbox.stream_id(self.ids["tests"]))), 1)

    def test_missing_or_tampered_private_review_never_records_a_decision(self):
        path = self.artifacts.root / (self.ids["delivery"] + ".json")
        payload = json.loads(path.read_text())
        payload["payload"]["details"]["plan"]["title"] = "changed"
        path.write_text(json.dumps(payload))
        with self.assertRaises(ApprovalError) as caught:
            self.decide("delivery")
        self.assertEqual(caught.exception.code, "review_integrity_error")
        self.assertIsNone(self.original_decision("delivery"))

    def test_registration_is_idempotent_and_catalog_capacity_is_bounded(self):
        self.assertEqual(self.inbox.register("tests", self.test.run_id), self.ids["tests"])
        self.assertEqual(len(self.store.verify_stream(CATALOG_STREAM)), 3)
        extra = self.fixture.fixture.prepare()
        with patch("aetheros.approvals.service.MAX_REVIEWS", 3):
            with self.assertRaises(ApprovalError) as caught:
                self.inbox.register("tests", extra.run_id)
        self.assertEqual(caught.exception.code, "approval_catalog_full")
        self.assertEqual(len(self.store.verify_stream(CATALOG_STREAM)), 3)

    def test_adapter_alias_cannot_register_the_same_request_twice(self):
        duplicate = ApprovalInbox(self.store, self.credentials, self.artifacts,
                                  {"alias": self.adapters["tests"]})
        with self.assertRaises(ApprovalError) as caught:
            duplicate.register("alias", self.test.run_id)
        self.assertEqual(caught.exception.code, "review_already_registered")

    def test_artifact_and_credential_stores_cannot_be_in_editable_workspace(self):
        unsafe = DeliveryArtifactStore(self.workspace.root / "unsafe-approval-artifacts")
        with self.assertRaises(ValueError):
            ApprovalInbox(self.store, self.credentials, unsafe, self.adapters)
        unsafe_credentials = ApprovalCredentials(self.store, unsafe)
        with self.assertRaises(ValueError):
            ApprovalInbox(self.store, unsafe_credentials, self.artifacts, self.adapters)

    def test_decision_write_plan_is_immutable_and_does_not_change_history(self):
        before = self.store.verify_stream(self.fixture.tests.stream_id(self.test.run_id))
        plan = self.fixture.tests.plan_decision(self.test, self.fixture.approve(self.test))
        with self.assertRaises(TypeError):
            plan.expected_heads["other"] = "a" * 64
        self.assertEqual(before, self.store.verify_stream(self.fixture.tests.stream_id(self.test.run_id)))
        self.assertEqual(len(plan.events), 1)

    def test_reopened_services_restore_pending_and_authenticated_reviews(self):
        result = self.decide("delivery", "denied")
        reopened_store = SQLiteEventStore(self.root / "ledger.sqlite")
        self.addCleanup(reopened_store.close)
        tasks = TaskOrchestrator(reopened_store)
        editor = WorkspaceTaskService(tasks, self.client, self.capabilities,
                                      review_store=self.fixture.fixture.reviews)
        tests = TestExecutionService(
            tasks, self.fixture.tests.snapshots, self.fixture.tests.evidence,
            self.fixture.fixture.backend, workspace=self.workspace,
            review_store=self.fixture.fixture.reviews,
        )
        delivery = GitHubDeliveryService(tests, self.fixture.reviews, self.fixture.results,
                                        self.fixture.connector)
        credentials = ApprovalCredentials(reopened_store, DeliveryArtifactStore(self.credentials.artifacts.root))
        principal = credentials.authenticate(self.grant.token)
        reopened = ApprovalInbox(reopened_store, credentials, DeliveryArtifactStore(self.artifacts.root), {
            "edit": WorkspaceApprovalAdapter(editor), "tests": TestApprovalAdapter(tests),
            "delivery": GitHubApprovalAdapter(delivery),
        })
        self.assertEqual(reopened.get_review(principal, self.ids["edit"])["status"], "pending")
        self.assertEqual(reopened.get_review(principal, self.ids["delivery"])["receipt"], result["receipt"])
        view = reopened.get_review(principal, self.ids["tests"])
        reopened.record_decision(principal, self.ids["tests"],
                                 **{key: view[key] for key in ("request_id", "action_digest", "review_digest")},
                                 decision="approved")
        self.assertEqual(self.inbox.get_review(self.principal, self.ids["tests"])["status"], "approved")

    def test_mismatched_store_adapter_is_rejected(self):
        different = SQLiteEventStore()
        self.addCleanup(different.close)
        credentials = ApprovalCredentials(different, DeliveryArtifactStore(self.root / "different-creds"))
        with self.assertRaises(ValueError):
            ApprovalInbox(different, credentials, self.artifacts, self.adapters)


if __name__ == "__main__":
    unittest.main()
