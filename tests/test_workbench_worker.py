"""Real SQLite and approval services. Substitute only Docker, Hermes and remote GitHub."""

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import multiprocessing
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.approvals import ApprovalError
from aetheros.approvals.cli import open_credentials
from aetheros.evaluation import TASKS
from aetheros.ledger.models import canonical_json
from aetheros.tasks.repair import RepairWorkflow
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery
from aetheros.workbench.host import Workbench, initialize
from aetheros.workbench.worker import Worker, _provider
from scripts.ci.github_fixture import GitHubFixture
from test_proposal_run import LocalRuntime
from test_test_execution import ControlledBackend, FileClient


class ProcessLoss(BaseException):
    pass


class LocalClient(FileClient):
    def __init__(self, config, session_id):
        super().__init__(config.workspace)
        self.session_id = session_id


def _compete_for_test(root, workflow_id, channel):
    # Spawn with an independent SQLite connection and no inherited directory lock.
    store, credentials = open_credentials(root)
    with store, channel:
        host = Workbench(root, credentials)
        worker = Worker(host, GitHubFixture, runtime=LocalRuntime())
        channel.send("ready")
        if not channel.poll(10) or channel.recv() != "run":
            raise AssertionError("test never entered the backend")
        channel.send((host.queue.read(workflow_id)["status"], worker.step(workflow_id)))


class WorkerTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root / "host"
        self.runtime = LocalRuntime()
        self.backend = ControlledBackend()
        self.enterContext(patch(
            "aetheros.workbench.host.WorkspaceWorkerConfig",
            side_effect=lambda root, python, workspace, timeout: SimpleNamespace(workspace=workspace),
        ))
        self.enterContext(patch("aetheros.workbench.host.WorkspaceWorkerClient", LocalClient))
        self.enterContext(patch("aetheros.workbench.host.DockerTestBackend", return_value=self.backend))
        store, credentials = open_credentials(self.root)
        with store:
            initialize(credentials, image_id=self.runtime.image_id,
                       test_image_id=self.backend.descriptor["image_id"],
                       hermes_python=Path("/usr/bin/python3"))
            self.grant = credentials.issue("alice")
            self.peer = credentials.issue("bob")
        self.restart()

    def restart(self):
        store, credentials = open_credentials(self.root)
        self.enterContext(store)
        self.host = Workbench(self.root, credentials)
        self.queue = self.host.queue
        self.inbox = self.host.inbox
        self.worker = Worker(self.host, GitHubFixture, runtime=self.runtime)
        self.principal = credentials.authenticate(self.grant.token)

    def submit(self, number=13):
        request = {"repository": "fixture/issue-export", "issue_number": number,
                   "request_id": str(uuid4())}
        attempts = self.runtime.calls
        self.identifier = self.queue.submit(self.principal, request)["id"]
        self.assertEqual(self.queue.submit(self.principal, request)["id"], self.identifier)
        self.assertEqual(self.job()["status"], "queued")
        self.assertEqual(self.runtime.calls, attempts)

    def job(self):
        return self.queue.read(self.identifier)

    def reach(self, status):
        for _ in range(10):
            job = self.job()
            if job["status"] == status:
                return job
            self.worker.step(self.identifier)
        self.fail(f"wanted {status}, got {self.job()}")

    def decide(self, approve=True):
        review_id = self.job()["review_id"]
        view = self.inbox.get_review(self.principal, review_id)
        self.assertEqual(view["status"], "pending")
        payload = {k: view[k] for k in ("request_id", "action_digest", "review_digest")}
        result = self.inbox.record_decision(
            self.principal, review_id, **payload, decision="approved" if approve else "denied",
        )
        self.assertEqual(result["status"], "approved" if approve else "denied")
        return result

    def development(self, *, good):
        values = [False, 0, "default"] if good else [True, 9, "default"]
        raw = canonical_json({"case": "config:development:1", "values": values}) + "\n"
        self.backend.status = "passed" if good else "failed"
        self.backend.override = lambda r: replace(r, stdout=raw)

    def test_public_tasks_use_the_offline_trial_replies_for_both_rounds(self):
        body = canonical_json({"messages": [{"content": canonical_json({"reply": {}})}]}).encode()
        for slug, case in TASKS.items():
            first = case.reference if slug == "pagination" else case.first
            second = case.first if slug == "timezone" else case.equivalent
            for number, expected in enumerate((first, second), 1):
                with self.subTest(case=slug, round=number):
                    provider = _provider({"case_id": slug, "round": number})
                    self.assertFalse(provider.live)
                    reply = json.loads(asyncio.run(provider.complete(body)))
                    message = reply["choices"][0]["message"]
                    self.assertEqual(json.loads(message["content"])["replacement"], expected)

    def test_query_feedback_reaches_second_edit_without_automatic_approval(self):
        self.submit(20)
        self.assertEqual(self.reach("awaiting_edit")["case_id"], "query")
        self.assertIn("urlencode", self.decide()["details"]["diff"])
        self.reach("awaiting_test")
        self.decide()
        raw = canonical_json({"case": "query:development:1", "values": ["tag=a+b&tag=c", "key=%26%3D"]})
        self.backend.status = "failed"
        self.backend.override = lambda r: replace(r, stdout=raw + "\n")
        self.restart()
        job = self.reach("awaiting_edit")
        self.assertEqual(job["round"], 2)
        self.assertEqual(job["rounds"][0]["feedback_codes"], ["query_space"])
        self.assertEqual(job["provider_attempts"], 2)
        self.assertEqual(len(self.backend.calls), 1)
        review = self.inbox.get_review(self.principal, job["review_id"])
        self.assertEqual(review["status"], "pending")

    def test_independent_decisions_across_restarts_end_in_one_simulated_draft(self):
        self.submit()
        receipts = []
        for number in (1, 2):
            job = self.reach("awaiting_edit")
            self.assertEqual(job["round"], number)
            self.restart()
            edit = self.decide()
            self.assertIn("def resolve", edit["details"]["diff"])
            self.assertEqual(self.job()["status"], "awaiting_edit")
            receipts.append(edit["action_digest"])
            self.restart()
            self.reach("awaiting_test")
            test = self.decide()
            receipts.append(test["action_digest"])
            self.assertEqual(len(self.backend.calls), number - 1)
            self.development(good=number == 2)
            self.restart()
        self.reach("awaiting_delivery")
        plan = self.decide()
        receipts.append(plan["action_digest"])
        self.assertEqual(len(set(receipts)), 5)
        self.restart()
        final = self.reach("published")
        self.assertEqual([r["outcome"] for r in final["rounds"]], ["repairable", "passed"])
        self.assertEqual(final["draft_commit"], plan["details"]["commit_sha"])
        self.assertEqual(final["provider_attempts"], 2)
        self.assertIsNone(final["total_tokens"])
        self.assertIsNone(final["estimated_micro_usd"])
        self.worker.step(self.identifier)
        self.assertEqual(self.runtime.calls, 2)
        self.assertEqual(len(self.backend.calls), 2)
        self.assertEqual(final["head"], self.job()["head"])

    def test_cancel_before_proposal_never_starts_a_model(self):
        self.submit()
        self.queue.cancel(self.principal, self.identifier)
        self.reach("cancelled")
        self.assertEqual(self.runtime.calls, 0)

    def test_cross_owner_review_is_not_found_and_cancel_fences_approval(self):
        self.submit()
        job = self.reach("awaiting_edit")
        peer = self.inbox.credentials.authenticate(self.peer.token)
        with self.assertRaises(ApprovalError) as wrong:
            self.inbox.get_review(peer, job["review_id"])
        self.assertEqual(wrong.exception.status_code, 404)
        view = self.inbox.get_review(self.principal, job["review_id"])
        self.queue.cancel(self.principal, self.identifier)
        with self.assertRaises(ApprovalError):
            self.inbox.record_decision(
                self.principal, job["review_id"], decision="approved",
                **{k: view[k] for k in ("request_id", "action_digest", "review_digest")},
            )
        self.reach("cancelled")
        self.assertFalse(self.backend.calls)

    def test_approved_edit_cancelled_before_dispatch_is_not_executed(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.queue.cancel(self.principal, self.identifier)
        self.reach("cancelled")
        self.assertEqual(self.backend.calls, [])
        self.assertFalse(any(e["status"] == "editing" for e in self.job()["events"]))

    def test_edit_denial_does_not_run_tests(self):
        self.submit(14)
        self.reach("awaiting_edit")
        self.decide(False)
        self.reach("denied")
        self.assertEqual(self.runtime.calls, 1)
        self.assertFalse(self.backend.calls)

    def test_test_denial_does_not_consume_the_docker_slot(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide(False)
        self.reach("denied")
        self.assertFalse(self.backend.calls)

    def test_test_unknown_blocks_second_round_and_delivery(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide()
        self.backend.lose_ack = True
        self.reach("unknown")
        self.restart()
        self.worker.step(self.identifier)
        self.assertEqual(len(self.backend.calls), 1)
        self.assertEqual(self.runtime.calls, 1)
        self.assertIsNone(self.job()["draft_commit"])

    def test_revoked_edit_after_approval_blocks_with_only_the_original_intent(self):
        self.submit()
        self.reach("awaiting_edit")
        receipt = self.decide()
        job = self.reach("editing")
        editor = self.host.services(job).editor
        review = WorkspaceReviewRecovery(editor).restore(job["ref"])
        action = review.proposal.action
        self.assertEqual(action.action_digest, receipt["action_digest"])
        workspace = editor.client.workspace
        editor.capabilities.revoke(workspace.manifest, request_id=str(uuid4()))
        self.restart()
        self.worker.step(self.identifier)
        status = self.job()
        self.assertEqual((status["status"], status["reason"]), ("blocked", "dispatch_denied"))
        self.assertFalse(self.worker.step(self.identifier))
        self.assertEqual((workspace.root / "solution.py").read_text(), TASKS["config"].before)
        events = self.host.store.verify_stream(action.stream_id)
        self.assertEqual([e.event_type for e in events], ["effect.intent_recorded"])
        self.assertFalse(self.backend.calls)

    def test_expired_dispatch_after_approval_does_not_stop_the_worker(self):
        for target in ("editing", "testing", "delivering"):
            with self.subTest(stage=target):
                self.submit()
                self.development(good=True)
                for step in ("edit", "test", "delivery"):
                    self.reach("awaiting_" + step)
                    self.decide()
                    if {"edit": "editing", "test": "testing", "delivery": "delivering"}[step] == target:
                        break
                self.reach(target)
                self.restart()
                live = self.host.services

                def expired(*args, **kwargs):
                    services = live(*args, **kwargs)
                    for executor in (services.editor, services.tests, services.delivery):
                        executor._clock = lambda: datetime.now(timezone.utc) + timedelta(days=1)
                    return services

                tests_before = len(self.backend.calls)
                with patch.object(self.host, "services", side_effect=expired):
                    result = self.reach("blocked")
                self.assertEqual(result["reason"], "dispatch_denied")
                self.assertEqual(tests_before, len(self.backend.calls))
                self.assertFalse(self.worker._cached[1].mutations)

    def test_unbound_directory_is_never_trusted_or_regranted(self):
        self.submit()
        self.reach("proposing")
        folder = self.root / ("source-" + self.identifier + "-1")
        folder.mkdir()
        marker = folder / "solution.py"
        marker.write_text("existing-private-data")
        self.restart()
        outcome = self.reach("blocked")
        self.assertNotIn("existing-private-data", str(outcome))
        self.assertEqual(marker.read_text(), "existing-private-data")
        self.assertEqual(self.runtime.calls, 0)
        self.submit(14)
        self.reach("awaiting_edit")

    def test_restart_between_each_domain_commit_and_queue_ack_never_repeats(self):
        self.submit()
        self.development(good=True)
        for before, after in (
            ("proposing", "awaiting_edit"), ("editing", "preparing_test"),
            ("preparing_test", "awaiting_test"), ("testing", "preparing_delivery"),
            ("preparing_delivery", "awaiting_delivery"), ("delivering", "published"),
        ):
            with self.subTest(stage=before):
                self.reach(before)
                with patch.object(self.queue, "advance", side_effect=ProcessLoss):
                    with self.assertRaises(ProcessLoss):
                        self.worker.step(self.identifier)
                self.assertEqual(self.job()["status"], before)
                self.restart()
                self.reach(after)
                if after.startswith("awaiting_"):
                    self.decide()
        self.assertFalse(self.worker._cached[1].mutations)
        self.assertEqual(self.runtime.calls, 1)
        self.assertEqual(len(self.backend.calls), 1)

    def interrupt_after_test(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide()
        job = self.reach("testing")
        # The test service committed its result, the parent has not classified it.
        with patch.object(RepairWorkflow, "settle", side_effect=ProcessLoss):
            with self.assertRaises(ProcessLoss):
                self.worker.step(self.identifier)
        self.restart()
        self.assertEqual(self.job()["head"], job["head"])
        return self.host.services(job).tests.read_result(job["ref"])

    def test_restart_after_test_settlement_releases_only_one_repair(self):
        self.development(good=False)
        result = self.interrupt_after_test()
        self.assertEqual(result.status, "failed")
        job = self.reach("repairing")
        self.assertEqual(job["rounds"][0]["evidence_digest"], result.evidence_digest)
        self.assertEqual(job["rounds"][0]["outcome"], "repairable")
        self.restart()
        second = self.reach("awaiting_edit")
        self.restart()
        self.assertFalse(self.worker.step(self.identifier))
        self.assertEqual(self.job()["head"], second["head"])
        review = self.inbox.get_review(self.principal, second["review_id"])
        self.assertEqual(review["status"], "pending")
        self.assertEqual(self.runtime.calls, 2)
        self.assertEqual([run for run, _ in self.backend.calls], [result.run_id])

    def test_cleanup_unconfirmed_stays_unknown_across_restart(self):
        self.backend.status = "unknown"
        # A successful exit alone cannot authorize repair or delivery.
        self.backend.override = lambda r: replace(r, exit_code=0)
        result = self.interrupt_after_test()
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.report["result"]["reason_code"], "cleanup_unconfirmed")
        self.assertFalse(result.report["result"]["cleanup_confirmed"])
        self.queue.cancel(self.principal, self.identifier)
        job = self.reach("unknown")
        self.assertEqual(job["rounds"][0]["test_status"], "unknown")
        self.assertEqual(job["rounds"][0]["evidence_digest"], result.evidence_digest)
        self.assertNotIn("PRIVATE_TEST_OUTPUT", canonical_json(job))
        self.assertIsNone(job["review_id"])
        self.assertIsNone(job["draft_commit"])
        self.restart()
        self.assertFalse(self.worker.step(self.identifier))
        self.assertEqual(self.runtime.calls, 1)
        self.assertEqual([run for run, _ in self.backend.calls], [result.run_id])

    def test_competing_process_cannot_steal_inflight_test(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide()
        job = self.reach("testing")
        test = self.host.services(job).tests.restore(job["ref"])
        # Credential setup briefly locks the directory too. Open both hosts
        # before the test starts so the competing call reaches Worker.step.
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe()
        observed = []

        def contend():
            parent.send("run")
            if parent.poll(10):
                observed.append(parent.recv())

        self.development(good=True)
        self.backend.before_run = contend
        process = ctx.Process(target=_compete_for_test, args=(self.root, self.identifier, child))
        with parent, child:
            process.start()
            try:
                self.assertTrue(parent.poll(10))
                self.assertEqual(parent.recv(), "ready")
                self.worker.step(self.identifier)
                process.join(10)
                self.assertEqual(process.exitcode, 0)
            finally:
                if process.is_alive():
                    process.kill()
                    process.join()
                process.close()
        self.assertEqual(observed, [("testing", False)])
        self.assertEqual(self.job()["status"], "preparing_delivery")
        self.assertEqual([run for run, _ in self.backend.calls], [test.run_id])
        effects = self.host.store.verify_stream(test.action.stream_id)
        self.assertEqual([e.event_type for e in effects].count("effect.dispatch_started"), 1)
        self.assertEqual(effects[-1].event_type, "effect.settled")

    def test_cancel_during_test_preserves_its_settlement_and_skips_delivery(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide()
        self.development(good=True)
        self.backend.before_run = lambda: self.queue.cancel(self.principal, self.identifier)
        job = self.reach("cancelled")
        self.assertEqual(job["rounds"][0]["test_status"], "passed")
        self.assertIsNone(job["draft_commit"])
        self.assertIsNone(job["review_id"])

    def test_loss_after_test_claim_is_unknown_even_after_restart(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide()
        self.reach("testing")

        def interrupt():
            raise ProcessLoss

        self.backend.before_run = interrupt
        with self.assertRaises(ProcessLoss):
            self.worker.step(self.identifier)
        self.restart()
        self.reach("unknown")
        self.assertEqual(len(self.backend.calls), 1)
        self.assertIsNone(self.job()["draft_commit"])

    def test_lost_private_candidate_does_not_trigger_a_second_request(self):
        self.submit()
        self.reach("proposing")
        with patch.object(self.queue, "advance", side_effect=ProcessLoss):
            with self.assertRaises(ProcessLoss):
                self.worker.step(self.identifier)
        self.worker.candidates.root.rename(self.root / "quarantined")
        self.restart()
        self.reach("blocked")
        self.assertEqual(self.runtime.calls, 1)

    def test_historical_receipts_allow_owner_to_recheck_exact_diff_but_never_decide(self):
        self.submit()
        self.reach("awaiting_edit")
        edit = self.decide()
        self.reach("awaiting_test")
        self.decide()
        self.development(good=False)
        job = self.reach("awaiting_edit")
        self.assertEqual(job["round"], 2)
        self.restart()
        detail = self.queue.get_workflow(self.principal, self.identifier)
        past = [event["receipt_id"] for event in detail["events"] if event.get("receipt_id")]
        self.assertEqual(len(past), 2)
        self.assertEqual(past[0], edit["review_id"])
        self.assertEqual(self.inbox.get_review(self.principal, past[0]), edit)
        peer = self.inbox.credentials.authenticate(self.peer.token)
        with self.assertRaises(ApprovalError) as wrong:
            self.inbox.get_review(peer, past[0])
        self.assertEqual(wrong.exception.status_code, 404)
        with self.assertRaises(ApprovalError) as archived:
            self.inbox.record_decision(
                self.principal, past[0], decision="approved",
                **{k: edit[k] for k in ("request_id", "action_digest", "review_digest")},
            )
        self.assertEqual(archived.exception.status_code, 404)
        self.assertEqual(len(self.inbox.list_reviews(self.principal)), 1)

    def test_over_budget_request_stops_before_invocation(self):
        from aetheros.integrations.hermes.completion import AdmissionError

        self.submit()
        with patch("aetheros.tasks.proposal_run.OneCompletion", side_effect=AdmissionError("input_budget")):
            job = self.reach("blocked")
        self.assertEqual(job["reason"], "input_budget")
        self.assertEqual(job["provider_attempts"], 0)
        self.assertEqual(self.runtime.calls, 0)
        self.assertIsNone(job["review_id"])

    def test_lost_draft_ack_is_never_replayed_or_reported_as_published(self):
        self.submit()
        self.reach("awaiting_edit")
        self.decide()
        self.reach("awaiting_test")
        self.decide()
        self.development(good=True)
        self.reach("awaiting_delivery")
        self.decide()
        fixture = self.worker._cached[1]
        fixture.lose_ack_at = "pull_request"
        self.reach("unknown")
        self.assertEqual(len(fixture.pulls), 1)
        self.assertIsNone(self.job()["draft_commit"])
        self.restart()
        self.assertFalse(self.worker.step(self.identifier))
        self.assertIsNone(self.worker._cached)

    def test_a_busy_worker_does_not_start_a_second_proposal(self):
        import fcntl
        import os

        self.submit()
        self.reach("proposing")
        lock = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertFalse(self.worker.step(self.identifier))
            self.assertEqual(self.runtime.calls, 0)
        finally:
            os.close(lock)
        self.reach("awaiting_edit")
        self.assertEqual(self.runtime.calls, 1)
