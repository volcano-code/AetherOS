#!/usr/bin/env python3
"""Verify review recovery across fresh host processes and a real Hermes worker.

The parent supplies an independently pinned workspace and explicit host capability
review fixtures to both subprocesses. This is not artifact-derived trust, owner
authentication, lease recovery, or a live-model test. Only a pending review with
an unconsumed effect intent may resume.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.effects.gateway import DispatchDenied, content_digest  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient,
    WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskExecutionError, TaskOrchestrator, TaskState  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_recovery import WorkspaceReviewRecovery  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402

BEFORE = "# RECOVERY_SOURCE_SENTINEL\ndef add(a, b):\n    return a - b\n"
AFTER = "# RECOVERY_CHANGE_SENTINEL\ndef add(a, b):\n    return a + b\n"
OWNER = "recovery-probe-owner"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def reviewed_capabilities(workspace: WorkspaceSpec) -> CapabilityRegistry:
    """Explicit host fixture; recovery itself must never synthesize this review."""
    capabilities = CapabilityRegistry()
    digest = "sha256:" + workspace.manifest.digest
    capabilities.review(
        workspace.manifest,
        approval=decide(
            ApprovalRequest("host-fixture-workspace-review", OWNER, digest),
            actor_id=OWNER, action_digest=digest, approve=True,
        ),
    )
    return capabilities


def identity(proposal, workspace: WorkspaceSpec) -> dict:
    return {
        "task_id": proposal.task_id,
        "effect_id": proposal.action.effect_id,
        "action_digest": proposal.action.action_digest,
        "session_id": proposal.action.scope.hermes_session_id,
        "workspace_digest": workspace.digest,
        "workspace_descriptor": workspace.to_dict(),
        "diff_digest": content_digest(proposal.preview.unified_diff),
        "approval_request_id": proposal.approval_request.request_id,
    }


def child_stage(stage: str, configuration: dict) -> dict:
    directory = Path(configuration["directory"])
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    task_id = configuration["task_id"]
    approved = configuration["approved"]
    capabilities = reviewed_capabilities(workspace)
    artifacts = WorkspaceReviewStore(directory / "private-reviews")
    with SQLiteEventStore(directory / "ledger.sqlite") as store:
        tasks = TaskOrchestrator(store)
        if stage == "produce":
            harness = HarnessSpec("workspace-recovery-probe", "Apply only the reviewed text edit.")
            client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
                hermes_root=Path(configuration["hermes_root"]),
                python_executable=Path(configuration["python"]),
                workspace=workspace, timeout_seconds=30,
            ))
            capabilities.pin(client.session_id, workspace.manifest)
            service = WorkspaceTaskService(tasks, client, capabilities, review_store=artifacts)
            tasks.create_task(
                user_id=OWNER, goal="Review an exact workspace change before a host restart",
                harness=harness, task_id=task_id,
            )
            proposal = service.prepare(
                task_id, harness=harness, path="addition.py", replacement=AFTER,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            recovery = WorkspaceReviewRecovery(service, artifacts)
            receipt = decide(
                proposal.approval_request, actor_id=OWNER,
                action_digest=proposal.action.action_digest, approve=approved,
            )
            recovery.record_decision(proposal, receipt)
            restored = recovery.restore(task_id)
            require(tasks.get_task(task_id).state is TaskState.WAITING_APPROVAL,
                    "Producer did not leave a pending review")
            require((workspace.root / "addition.py").read_text() == BEFORE,
                    "Producer changed a file before the restart")
            return {
                "pid": os.getpid(), "identity": identity(proposal, workspace),
                "artifact_digest": restored.artifact_digest,
                "decision": restored.approval.status.value,
            }

        recovery = WorkspaceReviewRecovery.reopen(
            tasks, artifacts, task_id, capabilities=capabilities,
            expected_workspace=workspace, hermes_root=Path(configuration["hermes_root"]),
            python_executable=Path(configuration["python"]), timeout_seconds=30,
        )
        restored = recovery.restore(task_id)
        proposal = restored.proposal
        restored_identity = identity(proposal, recovery.service.client.workspace)
        require(restored.decision_recorded, "Consumer did not restore a durable decision")
        require(recovery.service.client.session_id == restored_identity["session_id"],
                "New worker client changed the reviewed session correlation")
        require((workspace.root / "addition.py").read_text() == BEFORE,
                "Recovery changed source content before execution")
        effects = EffectCoordinator(store)
        pending = effects.get(proposal.action.stream_id, proposal.action.effect_id)
        require(pending is not None and pending.status is EffectStatus.INTENT_RECORDED,
                "Recovery unexpectedly acquired or consumed a permit")
        checks = ["fresh_process_restores_exact_review", "restore_does_not_dispatch"]

        if not approved:
            opposite = decide(
                proposal.approval_request, actor_id=OWNER,
                action_digest=proposal.action.action_digest, approve=True,
            )
            try:
                recovery.service.execute(proposal, opposite)
            except (TaskExecutionError, DispatchDenied, ValueError):
                pass
            else:
                raise RuntimeError("New receipt overrode the durable owner denial")
            require(tasks.get_task(task_id).state is TaskState.WAITING_APPROVAL,
                    "Rejected decision replacement changed task state")
            require((workspace.root / "addition.py").read_text() == BEFORE,
                    "Rejected decision replacement changed source content")
            checks.append("durable_denial_cannot_be_replaced")

        result = recovery.service.execute(proposal, restored.approval)
        expected_state = TaskState.COMPLETED if approved else TaskState.CANCELLED
        require(result.task.state is expected_state, "Recovered decision did not reach its expected state")
        require(result.status == ("applied" if approved else "denied"),
                "Recovered execution returned an unexpected status")
        require((workspace.root / "addition.py").read_text() == (AFTER if approved else BEFORE),
                "Recovered decision produced unexpected file contents")
        events = store.verify_stream(proposal.action.stream_id)
        dispatch_count = sum(event.event_type == "effect.dispatch_started" for event in events)
        permit_count = sum(event.event_type == "effect.permit_issued" for event in events)
        require(dispatch_count == permit_count == int(approved),
                "Recovered execution did not consume the expected number of permits")
        settled = effects.get(proposal.action.stream_id, proposal.action.effect_id)
        expected_effect = EffectStatus.SUCCEEDED if approved else EffectStatus.INTENT_RECORDED
        require(settled is not None and settled.status is expected_effect,
                "Recovered effect was not settled or denied conservatively")
        decisions = [
            event for event in store.verify_stream(tasks.stream_id(task_id))
            if event.event_type == "workspace.approval_decided"
        ]
        require(len(decisions) == 1, "Restored execution appended another approval decision")
        checks.append("approved_real_worker_once" if approved else "denied_without_permit_or_write")
        try:
            recovery.service.execute(proposal, restored.approval)
        except (TaskExecutionError, DispatchDenied, ValueError):
            pass
        else:
            raise RuntimeError("Recovered completed decision was executed twice")
        require(sum(
            event.event_type == "effect.dispatch_started"
            for event in store.verify_stream(proposal.action.stream_id)
        ) == dispatch_count, "Replay appended another dispatch")
        checks.append("terminal_task_replay_denied")
        return {
            "pid": os.getpid(), "identity": restored_identity,
            "artifact_digest": restored.artifact_digest,
            "decision": restored.approval.status.value,
            "task_state": result.task.state.value, "effect_state": settled.status.value,
            "durable_dispatches": dispatch_count, "checks": checks,
        }


def run_stage(stage: str, configuration: dict) -> dict:
    result = subprocess.run(
        [sys.executable, "-I", str(Path(__file__).absolute()), "--child", stage],
        input=json.dumps(configuration), text=True, capture_output=True, timeout=60,
        env={"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
    )
    require(result.returncode == 0, f"{stage} subprocess failed: {result.stderr[-4000:]}")
    return json.loads(result.stdout)


def run_probe(hermes_root: Path, python_executable: Path) -> dict:
    sha = verify_hermes_checkout(hermes_root)
    scenarios = []
    for approved in (True, False):
        with tempfile.TemporaryDirectory(prefix="aetheros-recovery-probe-") as temporary:
            directory = Path(temporary)
            project = directory / "project"
            project.mkdir()
            (project / "addition.py").write_text(BEFORE, encoding="utf-8")
            workspace = WorkspaceSpec(project, ("addition.py",), "fresh-process-recovery")
            configuration = {
                "directory": str(directory), "workspace": workspace.to_dict(),
                "hermes_root": str(hermes_root), "python": str(python_executable),
                "task_id": "recover-approved" if approved else "recover-denied",
                "approved": approved,
            }
            produced = run_stage("produce", configuration)
            consumed = run_stage("consume", configuration)
            require(len({os.getpid(), produced["pid"], consumed["pid"]}) == 3,
                    "Recovery did not run in separate fresh host processes")
            require(produced["identity"] == consumed["identity"],
                    "Review identity changed across host restart")
            require(produced["artifact_digest"] == consumed["artifact_digest"],
                    "Artifact bytes changed across host restart")
            require(produced["decision"] == consumed["decision"],
                    "Owner decision changed across host restart")
            # Temporary host paths are not needed in the distributable report.
            consumed["identity"].pop("workspace_descriptor")
            scenarios.append({
                "scenario": "approved" if approved else "denied",
                "producer_pid": produced["pid"], "consumer_pid": consumed.pop("pid"),
                **consumed,
            })
    return {
        "status": "passed", "hermes_commit": sha, "python_version": sys.version.split()[0],
        "scope": "pending review recovery across fresh host processes and real pinned Hermes worker",
        "host_trust_source": "explicit reviewed capability fixtures, independent of artifact",
        "parent_pid": os.getpid(), "scenarios": scenarios,
        "checks_passed": sum(len(scenario["checks"]) for scenario in scenarios),
        "durable_dispatches": sum(scenario["durable_dispatches"] for scenario in scenarios),
        "live_provider_calls": 0, "llm_generated_proposal": False,
        "full_hermes_suite_run": False, "inflight_effect_recovery": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--child", choices=("produce", "consume"), help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if arguments.child:
        print(json.dumps(child_stage(arguments.child, json.load(sys.stdin))))
        return 0
    try:
        report = run_probe(
            arguments.hermes_root.expanduser().resolve(), arguments.python.expanduser().absolute(),
        )
    except Exception as exc:
        report = {"status": "failed", "error_type": type(exc).__name__, "error": str(exc)}
    serialized = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if arguments.output:
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(serialized, encoding="utf-8")
    print(serialized, end="")
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
