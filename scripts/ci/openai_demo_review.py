"""Fixture approval only for known offline refund edits in a disposable workspace."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects.gateway import content_digest
from aetheros.evaluation import agent_cases
from aetheros.integrations.hermes.source import verify_hermes_checkout
from aetheros.integrations.hermes.workspace_client import WorkspaceWorkerClient, WorkspaceWorkerConfig
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.tasks import TaskOrchestrator, TaskState
from aetheros.tasks.model_proposal import ProposalContext
from aetheros.tasks.proposal_run import proposal_stream_id
from aetheros.tasks.test_execution import TestExecutionService
from aetheros.tasks.workspace import WorkspaceTaskService
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore
from aetheros.testing.backend import DockerTestBackend, TestBackendResult
from aetheros.testing.evidence import TestEvidenceStore
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import WorkspaceEdit, WorkspaceSpec
from scripts.aetheros_test_execution_probe import _assert_removed, require


def _check_files(folder, expected):
    actual = {path.relative_to(folder).as_posix(): path.read_bytes()
              for path in folder.rglob("*") if path.is_file() and not path.is_symlink()}
    require(actual == {k: v.encode() for k, v in expected.items()}
            and not any(p.is_symlink() for p in folder.rglob("*")), "Unexpected workspace contents")


def _eligible(store, context, case, harness, candidate):
    require(any(case is agent_cases.DEMOS[key] for key in ("refund_east", "refund_west"))
            and type(context) is ProposalContext and type(candidate) is WorkspaceEdit
            and context.issue.body == case.issue and context.source == case.before
            and context.path == case.path and context.repair is None
            and candidate == WorkspaceEdit(case.path, context.source_sha256, case.reference),
            "Only the two exact offline refund fixtures may be reviewed")
    events = store.verify_stream(proposal_stream_id(context.task_id))
    require(len(events) == 2 and events[0].event_type == "model.proposal_reserved"
            and events[1].event_type == "model.proposal_settled", "Missing proposal evidence")
    report = events[1].payload
    require(report.get("mode") == "offline" and type(report.get("live_attempts")) is int
            and report["live_attempts"] == 0 and report.get("status") == "accepted"
            and report.get("context_digest") == context.digest
            and report.get("harness_digest") == harness.digest
            and report.get("candidate_digest") == content_digest(candidate.to_dict()),
            "Review requires a matching offline settlement")


def review_offline(root, store, context, case, harness, candidate, *, test_image_id, hermes_python):
    """Exercise the actual edit and test services without granting live proposals authority."""
    _eligible(store, context, case, harness, candidate)
    tasks = TaskOrchestrator(store)
    owner = tasks.get_task(context.task_id).user_id
    hermes = Path(__file__).resolve().parents[2] / "vendor" / "hermes"
    verify_hermes_checkout(hermes)
    backend = DockerTestBackend(test_image_id)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix="offline-review-") as directory:
        state = Path(directory).absolute()
        folder = state / "workspace"
        original = agent_cases.sources(case)
        for path, text in original.items():
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode())
        workspace = WorkspaceSpec(folder, (case.path,), case.slug, agent_cases.readonly(case))
        client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            hermes, Path(hermes_python).absolute(), workspace, 30,
        ))
        registry = CapabilityRegistry()
        manifest = workspace.manifest
        digest = "sha256:" + manifest.digest
        registry.review(manifest, approval=decide(
            ApprovalRequest("offline-demo-scope", owner, digest), actor_id=owner,
            action_digest=digest, approve=True,
        ))
        registry.pin(client.session_id, manifest)
        reviews = WorkspaceReviewStore(state / "reviews")
        editor = WorkspaceTaskService(tasks, client, registry, review_store=reviews)
        expires = datetime.now(timezone.utc) + timedelta(minutes=5)
        edit = editor.prepare_candidate(context, candidate, harness=harness, expires_at=expires)
        require(tasks.get_task(context.task_id).state is TaskState.WAITING_APPROVAL
                and edit.preview.edit == candidate, "Missing candidate review")
        _check_files(folder, original)
        edited = editor.execute(edit, decide(
            edit.approval_request, actor_id=owner, action_digest=edit.action.action_digest, approve=True,
        ))
        require(edited.task.state is TaskState.COMPLETED, "Edit did not complete")
        changed = {**original, case.path: case.reference}
        _check_files(folder, changed)

        snapshots = SnapshotStore(state / "snapshots")
        tests = TestExecutionService(tasks, snapshots, TestEvidenceStore(state / "evidence"), backend,
                                     workspace=workspace, review_store=reviews)
        run = tests.prepare(context.task_id, harness=harness, expires_at=expires)
        snapshots.validate(run.snapshot)
        require(run.snapshot.revision == snapshots.revision_for(workspace), "Stale test snapshot")
        tests.record_decision(run, decide(
            run.approval_request, actor_id=owner, action_digest=run.action.action_digest, approve=True,
        ))
        result = tests.execute(tests.restore(run.run_id), tests.decision(run.run_id))
        verified = tests.read_result(run.run_id)
        require(result.status == verified.status == "passed" and verified.report is not None
                and verified.report["snapshot_digest"] == run.snapshot.digest
                and verified.report["backend_digest"] == backend.digest, "Unverified test result")
        _assert_removed(backend, TestBackendResult.from_dict(verified.report["result"]))
        _check_files(folder, changed)

        def count(action):
            return sum(e.event_type == "effect.dispatch_started"
                       for e in store.verify_stream(action.stream_id))

        edits, runs = count(edit.action), count(run.action)
        require(edits == runs == 1, "Unexpected dispatch count")
        return {"status": "passed", "approval": "fixture", "edit_dispatches": edits,
                "test_dispatches": runs, "snapshot_digest": run.snapshot.digest,
                "cleanup_confirmed": True, "development_cases": len(case.development.outcomes)}
