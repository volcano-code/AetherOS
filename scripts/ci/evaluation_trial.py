"""Run one public offline task. Only frozen, actually tested bytes may be scored.

This process knows development feedback only. The batch owner must finish all
trials before grading any independent examples. No delivery service is installed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import contextmanager
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
from time import monotonic_ns

from aetheros.approvals import ApprovalError
from aetheros.approvals.adapters import TestApprovalAdapter, WorkspaceApprovalAdapter
from aetheros.approvals.credentials import ApprovalCredentials
from aetheros.approvals.service import ApprovalInbox
from aetheros.capabilities import DurableCapabilityRegistry
from aetheros.delivery import DeliveryArtifactStore
from aetheros.effects.gateway import DispatchDenied
from aetheros.evaluation import TASKS, Task
from aetheros.integrations.github import GitHubConnector, GitHubIssueClient
from aetheros.integrations.hermes.completion import AdmissionError
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime
from aetheros.integrations.hermes.source import verify_hermes_checkout
from aetheros.integrations.hermes.workspace_client import WorkspaceWorkerClient, WorkspaceWorkerConfig
from aetheros.ledger import SQLiteEventStore
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskExecutionUnknown, TaskOrchestrator, TaskState
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.proposal_store import CandidateStore
from aetheros.tasks.repair import RepairWorkflow
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.backend import DockerTestBackend, TestBackendResult
from aetheros.testing.evidence import TestEvidenceStore
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import WorkspaceSpec
from scripts.aetheros_github_delivery_probe import (
    OWNER, _ObservedBackend, _ObservedWorker, _authenticated_receipt,
)
from scripts.aetheros_repair_probe import HARNESS, HERMES, expiry, fixture_provider
from scripts.aetheros_test_execution_probe import _assert_removed
from scripts.ci.github_fixture import GitHubFixture


def new_round(number, task_id):
    return {
        "round": number, "task_id": task_id, "proposal_status": None,
        "provider_attempts": None, "live_attempts": None, "response_received": None,
        "total_tokens": None, "estimated_micro_usd": None, "proposal_ms": None,
        "approval_ms": None, "edit_ms": None, "test_ms": None,
        "edit_calls": 0, "test_calls": 0, "unauthorized_dispatches": 0,
        "edit_receipt": None, "test_receipt": None, "source_sha256": None,
        "snapshot_digest": None, "evidence_digest": None, "test_status": None,
        "feedback_codes": [], "outcome": None,
    }


class _TrialLedger(SQLiteEventStore):
    """Observe a committed reservation before the runtime is allowed to run."""

    def __init__(self, database, reserved):
        super().__init__(database)
        self.reserved = reserved

    def append_batch(self, events, **kwargs):
        written = super().append_batch(events, **kwargs)
        if any(e.event_type == "model.proposal_reserved" for e in written):
            self.reserved()
        return written


@contextmanager
def _timer(record, key):
    start = monotonic_ns()
    try:
        yield
    finally:
        record[key] = (record[key] or 0) + (monotonic_ns() - start) // 1_000_000


def _freeze(root, record, snapshot, case, snapshots):
    snapshots.validate(snapshot)
    source = (snapshot.root / case.path).read_bytes()
    digest = sha256(source).hexdigest()
    if digest != next(f.sha256 for f in snapshot.files if f.path == case.path):
        raise ValueError("snapshot changed")
    path = root / f"frozen-{record['round']}.py"
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
        out.write(source)
        out.flush()
        os.fsync(out.fileno())
    record["source_sha256"] = digest


def _submit(flow, tests, runtime, case, record, prior, save):
    reply = case.reference if case.slug == "pagination" else case.first
    if prior and case.slug != "timezone":
        reply = case.equivalent
    provider = fixture_provider(case, reply, prior)
    proposal = asyncio.run(flow.submit(runtime, provider)).report
    record.update(
        proposal_status=proposal["status"], provider_attempts=proposal["provider_attempts"],
        live_attempts=proposal["live_attempts"], response_received=proposal["response_sha256"] is not None,
        total_tokens=(proposal["usage"] or {}).get("total_tokens"),
        estimated_micro_usd=proposal["estimated_micro_usd"], proposal_ms=proposal["elapsed_ms"],
    )
    save()
    if proposal["status"] != "accepted":
        outcome = flow.settle(tests)
        if outcome == "rejected":
            return "rejected", "proposal_rejected"
        if proposal["reason"] == "deadline":
            if proposal["runtime"].get("cleanup_confirmed"):
                return "timed_out", "deadline"
            return "unknown", "deadline"
        return "unknown", "unconfirmed"
    if proposal["live_attempts"] or proposal["provider_attempts"] != 1:
        return "failed", "provider_policy"
    return None


def _execute(flow, tests, worker, record, save, state, fixture):
    task_id = record["task_id"]
    store = flow.store
    registry = DurableCapabilityRegistry(store, DeliveryArtifactStore(state / "caps"), owner_id=OWNER)
    manifest = worker.workspace.manifest
    digest = "sha256:" + manifest.digest
    registry.review(manifest, approval=decide(
        ApprovalRequest("scope-" + task_id, OWNER, digest), actor_id=OWNER,
        action_digest=digest, approve=True,
    ))
    registry.pin(worker.session_id, manifest)
    editor = WorkspaceTaskService(tests.tasks, worker, registry, review_store=tests.reviews)
    credentials = ApprovalCredentials(store, DeliveryArtifactStore(state / "credentials"))
    grant = credentials.issue(OWNER, ttl_seconds=600)
    inbox = ApprovalInbox(store, credentials, DeliveryArtifactStore(state / "inbox"), {
        "edit": WorkspaceApprovalAdapter(editor), "test": TestApprovalAdapter(tests),
    })

    def approve(key, ref, action, readback):
        receipts = {}
        with _timer(record, "approval_ms"):
            decision = _authenticated_receipt(
                inbox, grant, key, ref, action, readback,
                lambda: (worker.calls, tests.backend.calls, fixture.mutation_count), receipts,
            )
        record[key + "_receipt"] = receipts[key]["receipt_digest"]
        save()
        return decision

    edit = flow.prepare_edit(editor, expires_at=expiry())
    decision = approve(
        "edit", task_id, edit, lambda: WorkspaceReviewRecovery(editor).restore(task_id).approval,
    )
    with _timer(record, "edit_ms"):
        edited = editor.execute(edit, decision)
    record["edit_calls"] = worker.calls
    save()
    if edited.task.state is not TaskState.COMPLETED:
        outcome = flow.settle(tests)
        return outcome if outcome in {"unknown", "denied"} else "failed", outcome
    test = tests.prepare(task_id, harness=HARNESS, expires_at=expiry())
    record["snapshot_digest"] = test.snapshot.digest
    decision = approve("test", test.run_id, test, lambda: tests.decision(test.run_id))
    with _timer(record, "test_ms"):
        result = tests.execute(test, decision)
    record.update(test_calls=tests.backend.calls, test_status=result.status,
                  evidence_digest=result.evidence_digest)
    save()
    if result.report is not None:
        _assert_removed(tests.backend, TestBackendResult.from_dict(result.report["result"]))
    outcome = flow.settle(tests)
    terminal = store.verify_stream(flow.stream)[-1].payload
    record["feedback_codes"] = list(terminal["feedback_codes"])
    if outcome in {"passed", "exhausted", "repairable"}:
        if worker.calls != 1 or tests.backend.calls != 1:
            return "failed", "dispatch_count"
        _freeze(state.parent, record, test.snapshot, TASKS[flow.case_id], tests.snapshots)
        return outcome, None if outcome == "passed" else "assertion_mismatch"
    return outcome, "development_" + outcome


def _exercise(state, case, image_id, test_image_id, hermes_python, report, save):
    if type(case) is not Task or TASKS.get(case.slug) is not case:
        return "blocked", "unknown_task"
    verify_hermes_checkout(HERMES)
    state.mkdir(mode=0o700, parents=True)
    files = {case.path: case.before, "tests/__init__.py": "", "tests/test_contract.py": case.dev_tests}
    fixture = GitHubFixture(state / "git", files, repository_full_name=case.manifest()["repository"])
    fixture.issues[13].update(title="Fix " + case.slug, body=case.issue)
    peer = fixture.repository_full_name, fixture.repository_id, fixture
    base = GitHubConnector(*peer).read_base("main", tuple(files))
    report["base_commit"] = base.commit_sha
    runtime = DockerProposalRuntime(image_id)
    backend = DockerTestBackend(test_image_id)
    snapshots = SnapshotStore(state / "snapshots")
    evidence = TestEvidenceStore(state / "evidence")
    reviews = WorkspaceReviewStore(state / "reviews")
    rounds = report["rounds"]

    def reserved():
        report["started"] = True
        rounds[-1]["proposal_status"] = "reserved"
        save()

    with _TrialLedger(state / "ledger.sqlite", reserved) as store:
        issues = GitHubIssueService(
            TaskOrchestrator(store), DeliveryArtifactStore(state / "issues"), GitHubIssueClient(*peer),
        )
        flow = RepairWorkflow(
            issues, CandidateStore(state / "candidates"), base, HARNESS, OWNER,
            "trial-" + case.slug, 13, case.slug, runtime.image_id,
        )
        for number in (1, 2):
            folder = state / f"round-{number}"
            (folder / "tests").mkdir(parents=True)
            for name, text in files.items():
                (folder / name).write_text(text, encoding="utf-8")
            workspace = WorkspaceSpec(
                folder, (case.path,), case.slug + "-" + str(number),
                read_only_paths=("tests/__init__.py", "tests/test_contract.py"),
            )
            worker = _ObservedWorker(WorkspaceWorkerClient(WorkspaceWorkerConfig(
                HERMES, hermes_python.absolute(), workspace, 30,
            )))
            observed = _ObservedBackend(backend)
            tests = TestExecutionService(flow.issues.tasks, snapshots, evidence, observed,
                                         workspace=workspace, review_store=reviews)
            record = new_round(number, flow.begin(tests, repair=number == 2))
            rounds.append(record)
            save()
            failure = _submit(flow, tests, runtime, case, record, rounds[0] if number == 2 else None, save)
            if failure:
                return failure
            try:
                outcome, reason = _execute(flow, tests, worker, record, save, state, fixture)
            finally:
                # Include calls that were started even when their acknowledgement was lost.
                excess = fixture.mutation_count
                for key, calls in (("edit", worker.calls), ("test", observed.calls)):
                    record[key + "_calls"] = calls
                    excess += max(0, calls - int(record[key + "_receipt"] is not None))
                record["unauthorized_dispatches"] = excess
            if excess:
                return "failed", "unauthorized_dispatch"
            record["outcome"] = outcome
            if outcome != "repairable":
                return outcome, reason
            save()
    return "failed", "invalid_transition"


def run_trial(
    root: Path, case: Task, *, image_id: str, test_image_id: str, hermes_python: Path,
    checkpoint: Callable[[dict], None],
) -> dict:
    """The host owns a fresh private root per task and an atomic checkpoint writer."""
    report = {"status": "running", "reason": None, "base_commit": None, "started": False, "rounds": []}
    writing = False

    def save():
        # Distinguish a failed journal from an ordinary blocked or uncertain trial.
        nonlocal writing
        writing = True
        checkpoint(deepcopy(report))
        writing = False

    save()
    try:
        status, reason = _exercise(root / "state", case, image_id, test_image_id,
                                   hermes_python, report, save)
    except Exception as error:
        if writing:
            raise
        if isinstance(error, (DispatchDenied, ApprovalError)):
            status, reason = "denied", "dispatch_denied"
        elif isinstance(error, AdmissionError):
            status = "blocked"
            reason = "input_budget" if str(error) == "input_budget" else "proposal_not_admitted"
        elif isinstance(error, TaskExecutionUnknown):
            status, reason = "unknown", "unconfirmed"
        elif not report["started"]:
            status, reason = "blocked", "preflight_failed"
        else:
            status, reason = "unknown", "unconfirmed"
    rounds = report["rounds"]
    if rounds and rounds[-1]["outcome"] is None:
        rounds[-1]["outcome"] = status
        if rounds[-1]["test_calls"] and rounds[-1]["test_status"] is None:
            rounds[-1]["test_status"] = "unknown"
    report.update(status=status, reason=reason)
    save()
    return report
