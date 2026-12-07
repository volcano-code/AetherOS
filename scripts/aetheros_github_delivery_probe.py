#!/usr/bin/env python3
"""Probe Issue intake and real Hermes/Docker delivery with simulated GitHub writes.

A separate explicitly read-only mode checks the actual GitHub HTTPS transport.
Neither mode sends real GitHub writes. The full workflow uses independent local
Git object construction and a REST-shaped provider fixture. No LLM is called.
The explicit authenticated-approvals mode records the successful edit, test and
delivery decisions through the production credential/inbox boundary before the
original services execute them. Capability and fault-case receipts remain
trusted-host inputs; this mode does not exercise HTTP or an end-user browser.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.approvals.adapters import (  # noqa: E402
    GitHubApprovalAdapter, TestApprovalAdapter, WorkspaceApprovalAdapter,
)
from aetheros.approvals.credentials import ApprovalCredentials  # noqa: E402
from aetheros.approvals.service import ApprovalInbox  # noqa: E402
from aetheros.delivery import DeliveryArtifactStore  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.effects.gateway import DispatchDenied, content_digest  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.github import (  # noqa: E402
    GitHubConnector, GitHubHTTPTransport, GitHubIssueClient,
)
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient, WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import (  # noqa: E402
    TaskExecutionError, TaskExecutionUnknown, TaskOrchestrator, TaskState,
)
from aetheros.tasks.github_delivery import GitHubDeliveryService  # noqa: E402
from aetheros.tasks.github_issue import GitHubIssueService  # noqa: E402
from aetheros.tasks.test_execution import TestExecutionService  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery  # noqa: E402
from aetheros.testing.backend import DockerTestBackend, TestBackendResult  # noqa: E402
from aetheros.testing.evidence import TestEvidenceStore  # noqa: E402
from aetheros.testing.snapshot import SnapshotStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402
from scripts.aetheros_test_execution_probe import _assert_removed  # noqa: E402
from scripts.ci.github_fixture import GitHubFixture  # noqa: E402

OWNER = "github-delivery-probe-owner"
GOAL = "Fix addition and deliver a reviewed draft PR"
ISSUE_NUMBER = 13
BEFORE = "def add(a, b):\n    return a - b\n"
AFTER = "def add(a, b):\n    return a + b\n"
OUTPUT_SENTINEL = "PRIVATE_DELIVERY_TEST_OUTPUT"
HARNESS = HarnessSpec("github-delivery-probe", "Fix addition and deliver a reviewed draft PR.")


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _receipt(proposal):
    return decide(proposal.approval_request, actor_id=OWNER,
                  action_digest=proposal.action.action_digest, approve=True)


def _prepare(service, test_run_id):
    return service.prepare(
        test_run_id, harness=HARNESS, base_branch="main",
        title="Fix addition after reviewed isolated tests",
        body="The reviewed replacement passed the fixed isolated unittest profile.",
        commit_message="fix: correct addition", author_name="AetherOS Fixture",
        author_email="fixture@example.invalid",
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )


class _ObservedWorker:
    """Count calls while delegating unchanged to the real Hermes worker."""

    def __init__(self, delegate):
        self.delegate = delegate
        self.calls = 0

    @property
    def workspace(self):
        return self.delegate.workspace

    @property
    def session_id(self):
        return self.delegate.session_id

    def invoke(self, *args, **kwargs):
        self.calls += 1
        return self.delegate.invoke(*args, **kwargs)


class _ObservedBackend:
    """Count container execution calls without replacing the Docker boundary."""

    def __init__(self, delegate):
        self.delegate = delegate
        self.calls = 0

    def __getattr__(self, name):
        return getattr(self.delegate, name)

    def run(self, *args, **kwargs):
        self.calls += 1
        return self.delegate.run(*args, **kwargs)


def _authenticated_receipt(inbox, grant, adapter_key, reference, proposal, readback,
                           counters, records):
    """Record exact authenticated authority, then read the original domain DTO."""
    before = counters()
    review_id = inbox.register(adapter_key, reference)
    principal = inbox.credentials.authenticate(grant.token)
    view = inbox.get_review(principal, review_id)
    require(view["status"] == "pending" and view["owner_id"] == OWNER,
            "Authenticated review did not preserve the host-selected owner")
    effect = EffectCoordinator(inbox.store).get(proposal.action.stream_id, proposal.action.effect_id)
    require(effect is not None and effect.status is EffectStatus.INTENT_RECORDED,
            "Review already had execution authority before authenticated decision")
    result = inbox.record_decision(
        principal, review_id, request_id=view["request_id"],
        action_digest=view["action_digest"], review_digest=view["review_digest"],
        decision="approved",
    )
    effect = EffectCoordinator(inbox.store).get(proposal.action.stream_id, proposal.action.effect_id)
    require(effect is not None and effect.status is EffectStatus.INTENT_RECORDED
            and len(inbox.store.verify_stream(proposal.action.stream_id)) == 1,
            "Authenticated decision granted or consumed execution authority")
    require(counters() == before, "Recording an authenticated decision invoked an executor")
    approval = readback()
    expected = _receipt(proposal)
    require(approval == expected, "Original service did not read the authenticated owner decision")
    require(result["status"] == "approved" and result["receipt"]["credential_id"] == grant.credential_id,
            "Original decision lacks its atomically bound credential receipt")
    receipt = result["receipt"]
    records[adapter_key] = {
        "review_id": review_id, "decision_id": receipt["decision_id"],
        "receipt_digest": content_digest(receipt), "credential_id": grant.credential_id,
        "request_id": approval.request_id, "action_digest": approval.action_digest,
        "review_digest": view["review_digest"], "effect_status_at_decision": effect.status.value,
        "executor_calls_before": list(before), "executor_calls_after": list(counters()),
        "original_service_decision_readback": True,
    }
    return approval


class _OfflineTransport:
    descriptor = GitHubFixture.descriptor

    def __init__(self):
        self.calls = 0

    def request(self, *args, **kwargs):
        self.calls += 1
        raise AssertionError("historical reading must not call GitHub")


def _service_from_config(configuration, store, transport):
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    backend = DockerTestBackend(configuration["image_id"],
                                docker_path="/aetheros-no-docker-executable")
    require(not backend.docker_path.exists(), "Offline Docker path unexpectedly exists")
    tasks = TaskOrchestrator(store)
    tests = TestExecutionService(
        tasks, SnapshotStore(configuration["snapshots"]),
        TestEvidenceStore(configuration["test_evidence"]), backend,
        workspace=workspace, review_store=WorkspaceReviewStore(configuration["edit_reviews"]),
    )
    connector = GitHubConnector(configuration["repository"], configuration["repository_id"], transport)
    issues = GitHubIssueService(
        tasks, DeliveryArtifactStore(configuration["issue_artifacts"]),
        GitHubIssueClient(configuration["repository"], configuration["repository_id"], transport),
    )
    return GitHubDeliveryService(
        tests, DeliveryArtifactStore(configuration["delivery_reviews"]),
        DeliveryArtifactStore(configuration["delivery_results"]), connector, issue_service=issues,
    )


def _read_in_child(configuration):
    transport = _OfflineTransport()
    with SQLiteEventStore(configuration["ledger"]) as store:
        service = _service_from_config(configuration, store, transport)
        result = service.read_result(configuration["run_id"])
        unknown = service.read_result(configuration["unknown_run_id"])
        binding = service.issues.read(configuration["task_id"])
        require(canonical_json(binding.reference) == canonical_json(configuration["issue_reference"]),
                "Offline Issue binding differs from the original source")
        require(result.status == "published", "Offline result lost the settled publication")
        require(unknown.status == "unknown", "Observation incorrectly settled an UNKNOWN attempt")
        require(transport.calls == 0, "Offline read made a GitHub request")
        return {"status": "passed", "pid": os.getpid(), "evidence_digest": result.evidence_digest,
                "commit_sha": result.publication["commit_sha"],
                "unknown_status": unknown.status, "github_requests": transport.calls,
                "issue_digest": binding.issue.digest, "issue_reference_digest": binding.digest,
                "docker_executable_available": False}


def _execute_in_child(configuration):
    fixture = GitHubFixture(
        configuration["fixture_root"], configuration["baseline_files"],
        repository_full_name=configuration["repository"],
        repository_id=configuration["repository_id"],
    )
    fixture.issues[ISSUE_NUMBER] = configuration["fixture_issue"]
    with SQLiteEventStore(configuration["ledger"]) as store:
        service = _service_from_config(configuration, store, fixture)
        proposal = service.restore(configuration["run_id"])
        approval = service.decision(proposal.run_id)
        require(proposal.action.action_digest == configuration["action_digest"],
                "Fresh process restored a different approved delivery")
        binding = service.issues.read(configuration["task_id"])
        require(canonical_json(proposal.action.arguments["source"]["issue"])
                == canonical_json(binding.reference) == canonical_json(configuration["issue_reference"]),
                "Delivery approval lost its exact immutable Issue association")
        require(fixture.calls == [], "Restoring a review performed a remote request")
        authenticated = configuration.get("authenticated_delivery")
        if authenticated is not None:
            audit = store.verify_stream("approval-review:" + authenticated["review_id"])
            require(len(audit) == 2 and audit[-1].event_type == "approval.authenticated_decision"
                    and content_digest(audit[-1].payload) == authenticated["receipt_digest"],
                    "Fresh process lost the original authenticated delivery receipt")
            require(audit[-1].payload["decision_id"] == authenticated["decision_id"]
                    and audit[-1].payload["action_digest"] == approval.action_digest
                    and audit[-1].payload["request_id"] == approval.request_id
                    and audit[-1].payload["owner_id"] == approval.decided_by == OWNER,
                    "Fresh process changed the authenticated decision identity")
        active = proposal

        def require_consumed(method, path, payload):
            if method != "POST":
                return
            effect = EffectCoordinator(store).get(active.action.stream_id, active.run_id)
            require(effect is not None and effect.status is EffectStatus.DISPATCH_STARTED,
                    "GitHub mutation preceded durable permit consumption")
            steps = store.verify_stream(service.steps_stream_id(active.run_id))
            require(steps and steps[-1].payload["phase"] == "before",
                    "GitHub mutation preceded its durable step marker")

        fixture.before_request = require_consumed
        result = service.execute(proposal, approval)
        require(result.status == "published", "The fixture draft PR was not confirmed")
        require(fixture.mutation_count == 5 and len(fixture.pulls) == 1,
                "One approved delivery exceeded its fixed five mutations")
        require(fixture.refs["main"] == proposal.plan.base.commit_sha,
                "Delivery moved the reviewed parent branch")
        require(fixture.read_file(proposal.plan.commit_sha, "addition.py") == AFTER,
                "Actual Git object content differs from the tested replacement")
        for path, content in configuration["baseline_files"].items():
            if path != "addition.py":
                require(fixture.read_file(proposal.plan.commit_sha, path) == content,
                        "Delivery changed an unreviewed helper or untested sibling")
        pr = fixture.pulls[result.publication["pr_number"]]
        require(pr["draft"] is True and pr["merged"] is False,
                "Delivery did not leave a draft unmerged PR")
        require(binding.issue.url in pr["body"] and binding.issue.digest in pr["body"]
                and proposal.action.arguments["source"]["test_evidence_digest"] in pr["body"],
                "Draft PR lacks the bound Issue and test evidence provenance")
        require(binding.issue.body not in pr["body"] and binding.issue.title not in pr["title"],
                "Raw Issue source text entered the published PR")
        require(len(store.verify_stream(service.steps_stream_id(proposal.run_id))) == 10,
                "Delivery lacks the exact before/after mutation journal")
        try:
            service.execute(proposal, approval)
        except (TaskExecutionError, DispatchDenied, ValueError):
            pass
        else:
            raise RuntimeError("Completed delivery was replayed")
        require(fixture.mutation_count == 5, "Replay rejection still sent a mutation")
        require(service.observe(proposal.run_id).status == "matched",
                "Published fixture PR could not be independently observed")
        require(fixture.mutation_count == 5, "Read-only observation sent a mutation")

        # Lose the final acknowledgement after a second fixture PR really exists.
        # Observation must not grant another attempt or rewrite UNKNOWN history.
        uncertain = _prepare(service, configuration["test_run_id"])
        active = uncertain
        fixture.lose_ack_at = "pull_request"
        try:
            service.execute(uncertain, _receipt(uncertain))
        except TaskExecutionUnknown:
            pass
        else:
            raise RuntimeError("Lost provider acknowledgement did not remain UNKNOWN")
        require(fixture.mutation_count == 10 and len(fixture.pulls) == 2,
                "Lost acknowledgement retried a write or failed to exercise a real fixture effect")
        require(service.read_result(uncertain.run_id).status == "unknown",
                "Uncertain attempt was presented as a settled publication")
        observation = service.observe(uncertain.run_id)
        require(observation.status == "matched", "Read-only observation failed to find the lost-ack PR")
        require(service.read_result(uncertain.run_id).status == "unknown",
                "Remote observation rewrote the original attempt's settlement")
        try:
            service.execute(uncertain, _receipt(uncertain))
        except (TaskExecutionError, DispatchDenied, ValueError):
            pass
        else:
            raise RuntimeError("UNKNOWN delivery was replayed")
        require(fixture.mutation_count == 10, "UNKNOWN handling retried a provider mutation")

        # An Issue edited after approval invalidates the exact source before
        # claim. Keep the original private snapshot for historical reads.
        stale = _prepare(service, configuration["test_run_id"])
        active = stale
        fixture.issues[ISSUE_NUMBER] = {
            **fixture.issues[ISSUE_NUMBER],
            "body": fixture.issues[ISSUE_NUMBER]["body"] + "\nChanged after approval.",
            "updated_at": "2026-12-04T00:00:01Z",
        }
        mutation_count = fixture.mutation_count
        try:
            service.execute(stale, _receipt(stale))
        except (TaskExecutionError, DispatchDenied):
            pass
        else:
            raise RuntimeError("Delivery accepted an Issue edited after approval")
        stale_effect = EffectCoordinator(store).get(stale.action.stream_id, stale.run_id)
        require(fixture.mutation_count == mutation_count and stale_effect is not None
                and stale_effect.status is EffectStatus.INTENT_RECORDED,
                "Stale Issue rejection claimed execution or sent a mutation")
        require(service.issues.read(binding.task_id).digest == binding.digest,
                "Freshness verification rewrote the original Issue binding")
        for stream, expected_head in configuration["source_heads"].items():
            require(store.verify_stream(stream)[-1].event_hash == expected_head,
                    "Delivery rewrote completed edit/test history")
        streams = [*configuration["source_heads"],
                   service.stream_id(proposal.run_id), proposal.action.stream_id,
                   service.steps_stream_id(proposal.run_id),
                   service.observations_stream_id(proposal.run_id),
                   service.stream_id(uncertain.run_id), uncertain.action.stream_id,
                   service.steps_stream_id(uncertain.run_id),
                   service.observations_stream_id(uncertain.run_id),
                   service.stream_id(stale.run_id), stale.action.stream_id]
        events = [event for stream in streams for event in store.verify_stream(stream)]
        ledger_text = "\n".join(canonical_json(event.payload) for event in events)
        require(OUTPUT_SENTINEL not in ledger_text and "return a + b" not in ledger_text,
                "Raw source or test output entered the delivery ledger")
        require("PRIVATE_ISSUE_BODY" not in ledger_text and "PRIVATE_ISSUE_TITLE" not in ledger_text,
                "Raw Issue text entered a task, source, effect or delivery ledger")
        return {
            "status": "passed", "pid": os.getpid(), "run_id": proposal.run_id,
            "action_digest": proposal.action.action_digest, "plan_digest": proposal.plan.digest,
            "review_digest": proposal.review_digest, "evidence_digest": result.evidence_digest,
            "tree_sha": proposal.plan.tree_sha, "commit_sha": proposal.plan.commit_sha,
            "base_commit_sha": proposal.plan.base.commit_sha,
            "successful_mutations": 5, "successful_progress_events": 10,
            "unknown_run_id": uncertain.run_id, "unknown_remote_observation": observation.status,
            "unknown_status_after_observation": service.read_result(uncertain.run_id).status,
            "issue_number": binding.issue.number, "issue_url": binding.issue.url,
            "issue_digest": binding.issue.digest, "issue_reference_digest": binding.digest,
            "stale_issue_rejected_before_claim": True, "stale_issue_mutations": 0,
            "simulated_mutations_total": fixture.mutation_count, "simulated_pr_count": len(fixture.pulls),
            "github_network_writes": 0,
            "authenticated_delivery_receipt_verified": authenticated is not None,
        }


def _child(flag, configuration, directory):
    path = directory / (flag.removeprefix("--") + ".json")
    path.write_text(json.dumps(configuration), encoding="utf-8")
    path.chmod(0o600)
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), flag, str(path)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=60, check=False,
    )
    require(child.returncode == 0, "Delivery subprocess failed: " + child.stdout[-1500:])
    return json.loads(child.stdout)


def run_probe(image_id, *, runtime_provenance=None, hermes_root=ROOT / "vendor" / "hermes",
              authenticated_approvals=False):
    hermes_commit = verify_hermes_checkout(hermes_root)
    backend = _ObservedBackend(DockerTestBackend(image_id))
    authenticated_records = {}
    grant = None
    with tempfile.TemporaryDirectory(prefix="aetheros-github-delivery-") as temporary:
        directory = Path(temporary)
        files = {
            "addition.py": BEFORE, "tests/__init__.py": "",
            "tests/test_addition.py": (
                "import unittest\nfrom addition import add\n"
                "class Addition(unittest.TestCase):\n"
                "    def test_addition(self):\n"
                "        self.assertEqual(add(2, 3), 5)\n"
                f"        print({OUTPUT_SENTINEL!r})\n"
            ),
            "docs/untested.txt": "This sibling is outside the tested snapshot.\n",
        }
        workspace_root = directory / "workspace"
        for path, content in files.items():
            target = workspace_root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        workspace = WorkspaceSpec(workspace_root, tuple(p for p in files if p != "docs/untested.txt"),
                                  "github-delivery-probe")
        edit_reviews = WorkspaceReviewStore(directory / "edit-reviews")
        snapshots = SnapshotStore(directory / "snapshots")
        evidence = TestEvidenceStore(directory / "test-evidence")
        delivery_reviews = DeliveryArtifactStore(directory / "delivery-reviews")
        delivery_results = DeliveryArtifactStore(directory / "delivery-results")
        issue_artifacts = DeliveryArtifactStore(directory / "issue-artifacts")
        client = _ObservedWorker(WorkspaceWorkerClient(WorkspaceWorkerConfig(
            hermes_root=hermes_root, python_executable=Path(sys.executable),
            workspace=workspace, timeout_seconds=30,
        )))
        capabilities = CapabilityRegistry()
        manifest = workspace.manifest
        digest = "sha256:" + manifest.digest
        capabilities.review(manifest, approval=decide(
            ApprovalRequest("github-probe-capability", OWNER, digest), actor_id=OWNER,
            action_digest=digest, approve=True,
        ))
        capabilities.pin(client.session_id, manifest)
        fixture = GitHubFixture(directory / "fixture", files)
        connector = GitHubConnector(fixture.repository_full_name, fixture.repository_id, fixture)
        ledger = directory / "ledger.sqlite"
        with SQLiteEventStore(ledger) as store:
            tasks = TaskOrchestrator(store)
            edits = WorkspaceTaskService(tasks, client, capabilities, review_store=edit_reviews)
            issues = GitHubIssueService(
                tasks, issue_artifacts,
                GitHubIssueClient(fixture.repository_full_name, fixture.repository_id, fixture),
            )
            tests = TestExecutionService(tasks, snapshots, evidence, backend,
                                         workspace=workspace, review_store=edit_reviews)
            service = GitHubDeliveryService(
                tests, delivery_reviews, delivery_results, connector, issue_service=issues,
            )
            inbox = None
            if authenticated_approvals:
                credentials = ApprovalCredentials(store, DeliveryArtifactStore(directory / "approval-credentials"))
                grant = credentials.issue(OWNER, ttl_seconds=600)
                inbox = ApprovalInbox(
                    store, credentials, DeliveryArtifactStore(directory / "approval-reviews"),
                    {"edit": WorkspaceApprovalAdapter(edits), "test": TestApprovalAdapter(tests),
                     "github": GitHubApprovalAdapter(service)},
                )

            def authenticated_decision(key, reference, prepared, readback):
                return _authenticated_receipt(
                    inbox, grant, key, reference, prepared, readback,
                    lambda: (client.calls, backend.calls, fixture.mutation_count),
                    authenticated_records,
                )

            binding = issues.create_task(ISSUE_NUMBER, user_id=OWNER, goal=GOAL, harness=HARNESS)
            task = tasks.get_task(binding.task_id)
            require(task is not None and task.user_id == OWNER and task.goal == GOAL
                    and task.harness_digest == HARNESS.digest,
                    "Untrusted Issue text changed host-selected task authority")
            require(len(store.verify_stream(tasks.stream_id(task.task_id))) == 1
                    and len(store.verify_stream(binding.stream_id)) == 1,
                    "Issue intake did not create one task with one immutable association")
            edit = edits.prepare(task.task_id, harness=HARNESS, path="addition.py", replacement=AFTER,
                                 expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
            edit_approval = (authenticated_decision(
                "edit", task.task_id, edit,
                lambda: WorkspaceReviewRecovery(edits).restore(task.task_id).approval,
            ) if authenticated_approvals else _receipt(edit))
            edited = edits.execute(edit, edit_approval)
            require(edited.task.state is TaskState.COMPLETED, "Pinned Hermes edit did not complete")
            require(client.calls == 1, "Successful edit did not use one real worker invocation")
            test = tests.prepare(task.task_id, harness=HARNESS,
                                 expires_at=datetime.now(timezone.utc) + timedelta(minutes=5))
            test_approval = (authenticated_decision(
                "test", test.run_id, test, lambda: tests.decision(test.run_id),
            ) if authenticated_approvals else _receipt(test))
            tested = tests.execute(test, test_approval)
            require(tested.status == "passed", "Real Docker tests did not pass")
            require(backend.calls == 1, "Successful tests did not use one Docker execution")
            backend_result = TestBackendResult.from_dict(tested.report["result"])
            require("Ran 1 test" in backend_result.stderr and OUTPUT_SENTINEL in backend_result.stdout,
                    "Isolated tests did not execute the intended assertion")
            _assert_removed(backend, backend_result)
            proposal = _prepare(service, test.run_id)
            if authenticated_approvals:
                authenticated_decision("github", proposal.run_id, proposal,
                                       lambda: service.decision(proposal.run_id))
            else:
                service.record_decision(proposal, _receipt(proposal))
            restored = service.restore(proposal.run_id)
            require(restored.action.action_digest == proposal.action.action_digest,
                    "Review restoration changed the approved delivery")
            require(fixture.mutation_count == 0, "Preparing or approving a PR wrote to the provider")
            source_streams = [binding.stream_id, tasks.stream_id(task.task_id), edit.action.stream_id,
                              tests.stream_id(test.run_id), test.action.stream_id]
            source_heads = {stream: store.verify_stream(stream)[-1].event_hash
                            for stream in source_streams}
        configuration = {
            "workspace": workspace.to_dict(), "image_id": image_id, "ledger": str(ledger),
            "snapshots": str(snapshots.root), "test_evidence": str(evidence.root),
            "edit_reviews": str(edit_reviews.root), "delivery_reviews": str(delivery_reviews.root),
            "delivery_results": str(delivery_results.root), "fixture_root": str(fixture.root),
            "issue_artifacts": str(issue_artifacts.root), "fixture_issue": fixture.issues[ISSUE_NUMBER],
            "issue_reference": json.loads(canonical_json(binding.reference)), "task_id": task.task_id,
            "baseline_files": files, "repository": fixture.repository_full_name,
            "repository_id": fixture.repository_id, "run_id": proposal.run_id,
            "test_run_id": test.run_id, "action_digest": proposal.action.action_digest,
            "source_heads": source_heads,
        }
        if authenticated_approvals:
            configuration["authenticated_delivery"] = authenticated_records["github"]
        executed = _child("--execute-review-config", configuration, directory)
        configuration["unknown_run_id"] = executed["unknown_run_id"]
        historical = _child("--read-result-config", configuration, directory)
        require(executed["pid"] != os.getpid() and historical["pid"] not in {os.getpid(), executed["pid"]},
                "Cross-process review/result checks did not use independent interpreters")
        require(historical["evidence_digest"] == executed["evidence_digest"]
                and historical["commit_sha"] == executed["commit_sha"]
                and historical["issue_reference_digest"] == executed["issue_reference_digest"],
                "Offline evidence differs from the original delivery")
        if authenticated_approvals:
            require(executed["authenticated_delivery_receipt_verified"],
                    "Fresh process did not consume the authenticated delivery decision")
            secrets = (grant.token, hashlib.sha256(grant.token.encode("ascii")).hexdigest())
            for path in (ledger, Path(str(ledger) + "-wal")):
                if path.exists():
                    raw = path.read_bytes()
                    require(all(secret.encode() not in raw for secret in secrets),
                            "Authentication token or verifier entered the Ledger")
        checks = [
            "read_only_issue_intake_creates_one_host_owned_task_and_binding",
            "real_pinned_hermes_reviewed_edit", "real_docker_assertion_and_confirmed_cleanup",
            "prepare_approve_restore_have_zero_provider_writes",
            "fresh_process_restores_exact_approved_review",
            "approved_delivery_binds_exact_original_issue_snapshot",
            "durable_permit_and_step_markers_precede_mutations",
            "five_mutations_have_ten_durable_progress_events",
            "independent_git_objects_match_reviewed_tree_and_commit",
            "tested_helpers_and_untested_siblings_preserved",
            "only_new_draft_unmerged_pr_and_parent_unchanged",
            "completed_delivery_cannot_replay", "completed_source_histories_preserved",
            "private_source_and_output_absent_from_delivery_ledger",
            "private_issue_text_absent_from_ledger_and_pr",
            "draft_pr_contains_issue_and_test_evidence_digests",
            "lost_ack_after_fixture_pr_exists_stays_unknown_without_retry",
            "read_only_observation_does_not_settle_unknown_or_write",
            "changed_issue_rejected_before_claim_with_zero_mutations",
            "fresh_process_reads_exact_result_without_github_or_docker",
        ]
        if authenticated_approvals:
            checks.extend([
                "authenticated_edit_decision_precedes_real_hermes_dispatch",
                "authenticated_test_decision_precedes_real_docker_dispatch",
                "authenticated_delivery_decision_consumed_by_fresh_process",
            ])
        report = {
            "status": "passed", "python_version": sys.version.split()[0],
            "scope": ("Issue intake and real Hermes/Docker; simulated GitHub reads and writes "
                      "backed by actual local Git objects"),
            "hermes_commit": hermes_commit, "image_id": image_id,
            "runtime_provenance": runtime_provenance, "backend_digest": backend.digest,
            "test_run_id": test.run_id, "test_evidence_digest": tested.evidence_digest,
            "snapshot_revision": test.snapshot.revision, "harness_digest": HARNESS.digest,
            "container_id": backend_result.container_id, "termination_confirmed": True,
            "cleanup_confirmed": True, "checks_passed": len(checks), "checks": checks,
            "delivery": executed, "historical_read": historical,
            "live_provider_calls": 0, "llm_generated_proposal": False,
            "real_github_writes": 0, "github_provider_simulated": True,
            "full_hermes_suite_run": False,
            "authenticated_approvals": authenticated_approvals,
            "approval_boundary": "in_process_credential_and_inbox" if authenticated_approvals else "trusted_host_receipts",
            "http_approval_exercised": False,
            "authenticated_decisions": authenticated_records,
            "capability_and_fault_case_decisions": "trusted_host_receipts",
        }
        if authenticated_approvals:
            require(all(secret not in json.dumps(report) for secret in secrets),
                    "Authentication token or verifier entered the public report")
        return report


def run_read_only():
    class ReadOnlyTransport:
        def __init__(self, delegate):
            self.delegate = delegate
            self.calls = 0

        @property
        def descriptor(self):
            return self.delegate.descriptor

        def request(self, method, path, payload=None):
            require(method == "GET" and payload is None, "Read-only probe rejected a write")
            self.calls += 1
            return self.delegate.request(method, path, payload)

    token = os.environ.get("AETHEROS_READ_TOKEN")
    require(bool(token), "Read-only CI requires an explicit contents/Issues read credential")
    repository = os.environ["AETHEROS_READ_REPOSITORY"]
    repository_id = int(os.environ["AETHEROS_READ_REPOSITORY_ID"])
    branch = os.environ["AETHEROS_READ_BASE"]
    expected_sha = os.environ["AETHEROS_READ_SHA"]
    issue_number = int(os.environ["AETHEROS_READ_ISSUE_NUMBER"])
    transport = ReadOnlyTransport(GitHubHTTPTransport(token))
    connector = GitHubConnector(repository, repository_id, transport)
    base = connector.read_base(branch, ("README.md",))
    require(base.commit_sha == expected_sha, "Observed GitHub branch differs from the CI event SHA")
    issue = GitHubIssueClient(repository, repository_id, transport).read(issue_number)
    require(issue.repository_full_name == repository and issue.repository_id == repository_id
            and issue.number == issue_number,
            "Observed GitHub Issue differs from the explicitly selected source")
    plan = connector.build_plan(
        base, run_id=str(uuid4()),
        replacements={"README.md": base.files[0].content + "\n<!-- read-only CI fixture -->\n"},
        title="Read-only CI plan; never published", body="Validate reads and local planning only.",
        commit_message="test: read-only local planning", author_name="AetherOS Read Probe",
        author_email="probe@example.invalid", committed_at=datetime.now(timezone.utc),
    )
    return {
        "status": "passed", "scope": "real GitHub HTTPS reads and local plan construction only",
        "repository": repository, "repository_id": repository_id,
        "base_branch": branch, "base_commit_sha": base.commit_sha, "base_tree_sha": base.tree_sha,
        "plan_digest": plan.digest, "expected_tree_sha": plan.tree_sha,
        "expected_commit_sha": plan.commit_sha, "https_get_requests": transport.calls,
        "issue": {"number": issue.number, "id": issue.issue_id, "url": issue.url,
                  "state": issue.state, "snapshot_digest": issue.digest},
        "real_github_writes": 0, "publish_invoked": False, "live_provider_calls": 0,
        "checks_passed": 5, "checks": ["actual_github_https_and_repository_identity",
                                          "event_commit_and_git_tree_match",
                                          "reviewed_blob_content_hash_verified",
                                          "actual_issue_identity_and_private_snapshot_digest",
                                          "local_plan_without_publication"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-provenance", type=Path)
    parser.add_argument("--image-id")
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--read-only-github", action="store_true")
    parser.add_argument("--authenticated-approvals", action="store_true")
    parser.add_argument("--execute-review-config", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--read-result-config", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    try:
        if arguments.execute_review_config:
            report = _execute_in_child(json.loads(arguments.execute_review_config.read_text()))
        elif arguments.read_result_config:
            report = _read_in_child(json.loads(arguments.read_result_config.read_text()))
        elif arguments.read_only_github:
            report = run_read_only()
        else:
            provenance = (json.loads(arguments.runtime_provenance.read_text())
                          if arguments.runtime_provenance else None)
            image_id = arguments.image_id or (provenance or {}).get("image_id")
            require(bool(image_id), "An immutable local Docker image ID is required")
            if provenance:
                require(provenance["image_id"] == image_id, "Image ID differs from runtime provenance")
            report = run_probe(image_id, runtime_provenance=provenance,
                               hermes_root=arguments.hermes_root.expanduser().resolve(),
                               authenticated_approvals=arguments.authenticated_approvals)
    except Exception as exc:
        report = {"status": "failed", "error_type": type(exc).__name__, "error": str(exc)}
    raw = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(raw, encoding="utf-8")
    print(raw, end="")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
