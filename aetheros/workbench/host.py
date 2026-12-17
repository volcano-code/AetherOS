"""Pinned offline configuration and per-workspace, decision-only review routing."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from aetheros.approvals import ApprovalError
from aetheros.approvals.adapters import (
    GitHubApprovalAdapter, TestApprovalAdapter, WorkspaceApprovalAdapter,
)
from aetheros.approvals.service import ApprovalInbox
from aetheros.capabilities import DurableCapabilityRegistry
from aetheros.delivery import DeliveryArtifactStore
from aetheros.evaluation import agent_cases
from aetheros.tasks import agent_turn
from aetheros.integrations.github import GitHubConnector, GitHubIssueClient
from aetheros.integrations.hermes.local_qwen import profile
from aetheros.integrations.hermes.proposal_runtime import DockerProposalRuntime
from aetheros.integrations.hermes.workspace_client import WorkspaceWorkerClient, WorkspaceWorkerConfig
from aetheros.ledger import GENESIS_HASH
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskOrchestrator
from aetheros.tasks.github_delivery import GitHubDeliveryService
from aetheros.tasks.github_issue import GitHubIssueService
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.backend import DockerTestBackend
from aetheros.testing.evidence import TestEvidenceStore
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec

from .agent_evidence import before_edit, evidence
from .queue import WorkQueue
from .review import review_hint
from .patch import export

CONFIG = "workbench:offline-profile:v1"
REPOSITORY_ID = 4242
HERMES = Path(__file__).resolve().parents[2] / "vendor" / "hermes"


def initialize(credentials, *, image_id: str, test_image_id: str, hermes_python: Path,
               local_model=False, agent=False) -> None:
    """Only the local operator authorizes the fixed disposable workspace profile."""
    DockerProposalRuntime(image_id)
    DockerTestBackend(test_image_id)
    interpreter = hermes_python.expanduser().absolute()
    if not interpreter.is_file():
        raise ValueError("missing registry interpreter")
    credentials.store.append(
        stream_id=CONFIG, event_type="workbench.configured", actor_id="offline-host",
        payload={"image_id": image_id, "test_image_id": test_image_id,
                 "hermes_python": str(interpreter),
                 **({"local_model": profile()} if local_model or agent else {}),
                 **({"agent": agent_turn.profile()} if agent else {})},
        expected_previous_hash=GENESIS_HASH,
    )


def sources(job):
    return agent_cases.sources(agent_cases.PUBLIC[job["case_id"]])


class _ReviewTransport:
    """Same identity as the local Git simulation. HTTP cannot dispatch Git operations."""

    descriptor = {"type": "local-git-fixture-v1", "network": False}

    def request(self, *_args, **_kwargs):
        raise RuntimeError("review transport has no Git access")


@dataclass(frozen=True)
class _ReviewClient:
    workspace: WorkspaceSpec
    session_id: str


class _JobInbox(ApprovalInbox):
    """Join the cancellation/version guard to the original decision transaction."""

    def __init__(self, queue, job, artifacts, adapters, tests):
        super().__init__(queue.store, queue.credentials, artifacts, adapters)
        self.queue = queue
        self.workflow_id = job["id"]
        self.tests = tests

    def _snapshot(self, entry, envelope):
        job = self.queue.read(self.workflow_id)
        if (job["cancel_requested"] or job["review_id"] != entry["review_id"]
                or job["ref"] != entry["reference"] or job["owner_id"] != entry["owner_id"]):
            raise ApprovalError("workflow_changed", 409)
        guards = {}
        if self.queue.agent:
            if job["status"] == "awaiting_edit":
                guards = before_edit(self.queue.store, job, self.tests, job["ref"])
            else:
                _, guards = evidence(self.queue.store, job)
        adapter, snapshot = super()._snapshot(entry, envelope)
        return adapter, replace(snapshot, expected_heads={
            **snapshot.expected_heads, **guards, self.queue.stream_id(job["id"]): job["head"],
        })


class _ReviewRouter:
    """Resolve current reviews and read-only historical receipts for this owner. No task, executor or token creation."""

    def __init__(self, host):
        self.host, self.credentials = host, host.queue.credentials

    def _owned(self, principal):
        self.credentials.guard(principal)
        return [job for job in self.host.queue.list_jobs() if job["owner_id"] == principal.owner_id]

    def _lookup(self, principal, review_id, *, history=False):
        for job in self._owned(principal):
            if not job["cancel_requested"] and job["review_id"] == review_id:
                return self.host.services(job).inbox
            if history:
                # Reopen only a previously consumed review, using that round's
                # workspace. The ordinary inbox verifies the original receipt.
                for event in job["events"]:
                    if event.get("receipt_id") == review_id:
                        return self.host.services({**job, "round": event["round"]}).inbox
        raise ApprovalError("review_not_found", 404)

    @staticmethod
    def _public(view):
        # Omit host filesystem locations from the browser. Approval still binds
        # the full original artifact, including the workspace and snapshot IDs.
        details = view["details"]
        for key in ("workspace", "snapshot"):
            if key in details:
                details[key].pop("root", None)
        # Derived display annotation, outside the original artifact and decision payload.
        if view["kind"] == "workspace" and view["status"] == "pending":
            hint = review_hint(details)
            if hint:
                view["review_hint"] = hint
        return view

    def get_review(self, principal, review_id):
        inbox = self._lookup(principal, review_id, history=True)
        return self._public(inbox.get_review(principal, review_id))

    def record_decision(self, principal, review_id, **decision):
        inbox = self._lookup(principal, review_id)
        return self._public(inbox.record_decision(principal, review_id, **decision))

    def list_reviews(self, principal):
        jobs = [job for job in self._owned(principal)
                if job["review_id"] and not job["cancel_requested"]]
        if not jobs:
            return []
        active = {j["review_id"] for j in jobs}
        inbox = self.host.services(jobs[0]).inbox
        return [v for v in inbox.list_reviews(principal) if v["review_id"] in active]


@dataclass(frozen=True)
class Services:
    editor: WorkspaceTaskService
    tests: TestExecutionService
    delivery: GitHubDeliveryService
    inbox: _JobInbox


class Workbench:
    def __init__(self, root: Path, credentials):
        self.root = Path(root).expanduser().absolute()
        self.queue = WorkQueue(credentials)
        self.store = self.queue.store
        config = self.store.verify_stream(CONFIG)
        if (len(config) != 1 or config[0].event_type != "workbench.configured"
                or credentials.artifacts.root.parent != self.root):
            raise ValueError("initialize this private workbench first")
        self.config = config[0].payload
        self.local_model = "local_model" in self.config
        if self.local_model and self.config["local_model"] != profile():
            raise ValueError("local inference profile changed")
        self.agent = "agent" in self.config
        if self.agent and (not self.local_model or self.config["agent"] != agent_turn.profile()):
            raise ValueError("agent configuration changed")
        self.queue.agent = self.agent
        self.queue.local_model = self.local_model
        self.queue.patch_export = lambda job: export(self, job)
        self.tasks = TaskOrchestrator(self.store)
        self.inbox = _ReviewRouter(self)
        self.backend = DockerTestBackend(self.config["test_image_id"])
        self.reviews = WorkspaceReviewStore(self.root / "edits")
        self.snapshots = SnapshotStore(self.root / "snapshots")
        self.evidence = TestEvidenceStore(self.root / "evidence")
        self.capabilities = DeliveryArtifactStore(self.root / "capabilities")
        self.artifacts = DeliveryArtifactStore(self.root / "approval-reviews")
        self.issue_store = DeliveryArtifactStore(self.root / "issue-sources")
        self.plans = DeliveryArtifactStore(self.root / "plans")
        self.results = DeliveryArtifactStore(self.root / "results")

    def _workspace(self, job, registry, *, create):
        key = job["id"] + "-" + str(job["round"])
        stream = "workbench:workspace:" + key
        history = self.store.verify_stream(stream)
        folder = self.root / ("source-" + key)
        if history:
            if len(history) != 1 or history[0].event_type != "workbench.workspace_pinned":
                raise ValueError("invalid workspace identity")
            record = history[0].payload
            scope = WorkspaceSpec.from_dict(record["workspace"])
            if scope.root != folder or scope.workspace_id != key:
                raise ValueError("wrong workspace")
            ScopedWorkspace(scope).validate_identity()
            return scope, record["session_id"]
        if not create:
            raise ValueError("missing original workspace")
        # Never re-use an unbound directory after a crash or reconstruct authority
        # from mutable files. The profile grants only this new synthetic copy.
        folder.mkdir(mode=0o700)
        (folder / "tests").mkdir(mode=0o700)
        for path, text in sources(job).items():
            (folder / path).parent.mkdir(mode=0o700, exist_ok=True)
            with (folder / path).open("x", encoding="utf-8") as handle:
                handle.write(text)
        scope = WorkspaceSpec(folder, ("solution.py",), key,
                              read_only_paths=agent_cases.readonly(agent_cases.PUBLIC[job["case_id"]]))
        session = "registry-worker:" + str(uuid4())
        digest = "sha256:" + scope.manifest.digest
        owner = job["owner_id"]
        registry.review(scope.manifest, approval=decide(
            ApprovalRequest("offline-scope-" + key, owner, digest), actor_id=owner,
            action_digest=digest, approve=True,
        ))
        registry.pin(session, scope.manifest)
        self.store.append(
            stream_id=stream, event_type="workbench.workspace_pinned", actor_id="offline-host",
            payload={"workspace": scope.to_dict(), "session_id": session},
            expected_previous_hash=GENESIS_HASH,
        )
        return scope, session

    def services(self, job, *, fixture=None) -> Services:
        capabilities = DurableCapabilityRegistry(
            self.store, self.capabilities, owner_id=job["owner_id"],
        )
        workspace, session = self._workspace(
            job, capabilities, create=fixture is not None and job["status"] == "proposing",
        )
        if fixture is None:
            client = _ReviewClient(workspace, session)
            fixture = _ReviewTransport()
        else:
            client = WorkspaceWorkerClient(
                WorkspaceWorkerConfig(HERMES, Path(self.config["hermes_python"]), workspace, 30),
                session_id=session,
            )
        editor = WorkspaceTaskService(self.tasks, client, capabilities, review_store=self.reviews)
        tests = TestExecutionService(
            self.tasks, self.snapshots, self.evidence, self.backend,
            workspace=workspace, review_store=self.reviews,
        )
        peer = job["repository"], REPOSITORY_ID, fixture
        issues = GitHubIssueService(self.tasks, self.issue_store, GitHubIssueClient(*peer))
        delivery = GitHubDeliveryService(
            tests, self.plans, self.results, GitHubConnector(*peer), issue_service=issues,
        )
        inbox = _JobInbox(self.queue, job, self.artifacts, {
            "edit": WorkspaceApprovalAdapter(editor), "test": TestApprovalAdapter(tests),
            "github": GitHubApprovalAdapter(delivery),
        }, tests)
        return Services(editor, tests, delivery, inbox)
