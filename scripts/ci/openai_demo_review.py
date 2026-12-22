"""Disposable refund workspace. Fixture approvals and operator claims stay separate."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from aetheros.capabilities import CapabilityRegistry
from aetheros.effects.gateway import content_digest
from aetheros.evaluation import agent_cases
from aetheros.evaluation.oracle import check_development, grade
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
    return _exercise(root, store, context, case, harness, candidate, test_image_id, hermes_python)


def review_approved(root, session, candidate, decision, *, test_image_id, hermes_python):
    """Apply the exact approved edit once, in a fresh workspace, without model access."""
    return _exercise(root, session.store, session.context(), agent_cases.DEMOS[session.case_id],
                     session.harness, candidate, test_image_id, hermes_python, decision=decision)


def _exercise(root, store, context, case, harness, candidate, test_image_id,
              hermes_python, *, decision=None):
    def check_cancel():
        if decision is not None:
            require(not (root / "CANCEL").exists(), "Review cancelled")

    if decision is None:
        _eligible(store, context, case, harness, candidate)
    else:
        from aetheros.tasks.openai_review import recover, review_stream
        from aetheros.tasks.openai_session import Session

        session = Session(case.slug, store)
        claim, = store.verify_stream(review_stream(context.task_id))
        recovered, summary, _ = recover(session, root)
        require(case is agent_cases.DEMOS[case.slug] and context == session.context()
                and claim == decision and claim.actor_id == session.owner
                and claim.event_type == "openai.review_approved" and candidate == recovered
                and claim.payload["candidate_digest"] == summary["candidate_digest"]
                and claim.payload["patch_sha256"] == summary["patch_sha256"]
                and claim.payload["backend_digest"] == DockerTestBackend(test_image_id).digest
                and not (root / "CANCEL").exists(), "Missing matching operator decision")
        # Consume before dispatch. An interrupted run may be inspected, never replayed.
        store.append(stream_id=claim.stream_id, event_type="openai.review_started",
                     actor_id=session.owner, payload={"candidate_digest": summary["candidate_digest"]},
                     expected_previous_hash=claim.event_hash)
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
        check_cancel()
        edited = editor.execute(edit, decide(
            edit.approval_request, actor_id=owner, action_digest=edit.action.action_digest, approve=True,
        ))
        require(edited.task.state is TaskState.COMPLETED, "Edit did not complete")
        changed = {**original, case.path: candidate.replacement}
        _check_files(folder, changed)

        snapshots = SnapshotStore(state / "snapshots")
        tests = TestExecutionService(tasks, snapshots, TestEvidenceStore(state / "evidence"), backend,
                                     workspace=workspace, review_store=reviews)
        run = tests.prepare(context.task_id, harness=harness, expires_at=expires)
        snapshots.validate(run.snapshot)
        require(run.snapshot.revision == snapshots.revision_for(workspace), "Stale test snapshot")
        check_cancel()
        tests.record_decision(run, decide(
            run.approval_request, actor_id=owner, action_digest=run.action.action_digest, approve=True,
        ))
        check_cancel()
        result = tests.execute(tests.restore(run.run_id), tests.decision(run.run_id))
        verified = tests.read_result(run.run_id)
        require(result.status == verified.status and verified.status in {"passed", "failed"}
                and verified.report is not None
                and verified.report["snapshot_digest"] == run.snapshot.digest
                and verified.report["backend_digest"] == backend.digest, "Unverified test result")
        execution = TestBackendResult.from_dict(verified.report["result"])
        _assert_removed(backend, execution)
        _check_files(folder, changed)

        def count(action):
            return sum(e.event_type == "effect.dispatch_started"
                       for e in store.verify_stream(action.stream_id))

        edits, runs = count(edit.action), count(run.action)
        require(edits == runs == 1, "Unexpected dispatch count")
        checks = {"status": verified.status, "approval": "fixture", "edit_dispatches": edits,
                  "test_dispatches": runs, "snapshot_digest": run.snapshot.digest,
                  "cleanup_confirmed": True, "development_cases": len(case.development.outcomes)}
        if decision is None:
            require(verified.status == "passed", "Offline reference did not pass")
            return checks
        development = check_development(case, execution)
        require(development.status == verified.status, "Invalid development observations")
        # The independent driver runs in a second new checkout after candidate freeze.
        check_cancel()
        independent = grade(case, candidate.replacement, backend, suite="independent")
        require(independent.status in {"passed", "failed"} and independent.backend_digest == backend.digest,
                "No independent observations")
        return {**checks, "approval": "operator_digest", "independent_runs": 1,
                "status": "passed" if development.status == independent.status == "passed" else "failed",
                "source_sha256": independent.source_sha256, "backend_digest": backend.digest,
                **{g.suite: {"status": g.status, "matched": g.matched, "total": g.total,
                             "suite_sha256": g.suite_sha256}
                   for g in (development, independent)}}
