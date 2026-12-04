#!/usr/bin/env python3
"""Probe leases, fencing and explicit recovery through the pinned Hermes worker.

All proposals, approvals and operator evidence are explicit host fixtures. The
slow-start wrapper and discarded acknowledgement are private probe fault
injection, not production worker hooks. No model/provider or arbitrary agent
command is involved; this does not claim full Hermes containment or a sandbox.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient, WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskExecutionUnknown, TaskOrchestrator, TaskState  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_execution_recovery import WorkspaceExecutionRecovery  # noqa: E402
from aetheros.tasks.workspace_lease import LeaseStatus  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.workspaces.fencing import WorkspaceFenceStore, WorkspaceFenceToken  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402

BEFORE = "def add(a, b):\n    return a - b\n"
AFTER = "def add(a, b):\n    return a + b\n"
OWNER = "lease-probe-owner"
STARTUP_DELAY_SECONDS = 1.4
LEASE_SECONDS = 1.0


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


class DelayedWorkerClient(WorkspaceWorkerClient):
    """Private probe wrapper delays the real worker; its source is unchanged."""

    def __init__(self, config, wrapper):
        super().__init__(config)
        self.wrapper = wrapper

    def _command(self):
        original = super()._command()
        return [original[0], "-I", "-B", str(self.wrapper), original[-1]]


class ObservedClient:
    def __init__(self, delegate, *, discard_reply=False, revoke_before_worker=False):
        self.delegate = delegate
        self.discard_reply = discard_reply
        self.revoke_before_worker = revoke_before_worker
        self.invocations = 0
        self.before_call = None

    @property
    def workspace(self):
        return self.delegate.workspace

    @property
    def session_id(self):
        return self.delegate.session_id

    def invoke(self, arguments, *, fence, heartbeat=None):
        if self.before_call is not None:
            self.before_call()
        self.invocations += 1
        if self.revoke_before_worker:
            WorkspaceFenceStore.from_token(fence).revoke(fence, self.workspace)
            # Deliberately omit the parent's early-cancellation heartbeat for
            # this transport-only fault injection. The real worker must itself
            # reject its revoked token at the file boundary. The surrounding
            # service has already durably consumed its permit.
            result = self.delegate.invoke(arguments, fence=fence)
        else:
            result = self.delegate.invoke(arguments, fence=fence, heartbeat=heartbeat)
        if self.discard_reply:
            raise ConnectionError("probe discarded the real worker acknowledgement")
        return result


def build_service(tasks, artifacts, workspace, configuration, *, mode):
    config = WorkspaceWorkerConfig(
        Path(configuration["hermes_root"]), Path(configuration["python"]),
        workspace, timeout_seconds=30,
    )
    if mode == "heartbeat":
        wrapper = Path(configuration["directory"]) / "delayed-worker.py"
        wrapper.write_text(
            "import runpy, sys, time\n"
            f"time.sleep({STARTUP_DELAY_SECONDS!r})\n"
            "runpy.run_path(sys.argv[1], run_name='__main__')\n",
            encoding="utf-8",
        )
        delegate = DelayedWorkerClient(config, wrapper)
    else:
        delegate = WorkspaceWorkerClient(config)
    client = ObservedClient(
        delegate, discard_reply=mode == "lost_ack", revoke_before_worker=mode == "stale_token",
    )
    capabilities = CapabilityRegistry()
    manifest = workspace.manifest
    digest = "sha256:" + manifest.digest
    capabilities.review(manifest, approval=decide(
        ApprovalRequest("host-fixture-capability", OWNER, digest),
        actor_id=OWNER, action_digest=digest, approve=True,
    ))
    capabilities.pin(client.session_id, manifest)
    service = WorkspaceTaskService(
        tasks, client, capabilities, review_store=artifacts,
        lease_ttl_seconds=LEASE_SECONDS if mode == "heartbeat" else 30,
    )
    return service, client


def prepare(service, task_id):
    harness = HarnessSpec("lease-probe", "Apply only the exact reviewed source replacement.")
    service.tasks.create_task(
        user_id=OWNER, goal="Exercise reviewed worker ownership", harness=harness, task_id=task_id,
    )
    proposal = service.prepare(
        task_id, harness=harness, path="addition.py", replacement=AFTER,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    approval = decide(
        proposal.approval_request, actor_id=OWNER,
        action_digest=proposal.action.action_digest, approve=True,
    )
    return proposal, approval


def execution_facts(tasks, service, proposal):
    action = proposal.action
    effect = EffectCoordinator(tasks.store).get(action.stream_id, action.effect_id)
    lease = service.leases.read(service.client.workspace.digest)
    require(effect is not None and lease is not None, "Missing effect or ownership evidence")
    claims = [event for event in tasks.store.verify_stream(tasks.stream_id(proposal.task_id))
              if event.event_type == "workspace.worker_claimed"]
    require(len(claims) == 1, "Execution does not have one exact worker claim")
    token = WorkspaceFenceToken.from_dict(claims[0].payload["fence"])
    dispatches = sum(event.event_type == "effect.dispatch_started"
                     for event in tasks.store.verify_stream(action.stream_id))
    return effect, lease, token, dispatches


def normal_scenario(configuration, *, mode):
    directory = Path(configuration["directory"])
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    artifacts = WorkspaceReviewStore(directory / "private-reviews")
    with SQLiteEventStore(directory / "ledger.sqlite") as store:
        tasks = TaskOrchestrator(store)
        service, client = build_service(tasks, artifacts, workspace, configuration, mode=mode)
        proposal, approval = prepare(service, configuration["task_id"])

        def require_consumed():
            effect = EffectCoordinator(store).get(proposal.action.stream_id, proposal.action.effect_id)
            require(effect is not None and effect.status is EffectStatus.DISPATCH_STARTED,
                    "Probe attempted to start a worker before durable permit consumption")

        client.before_call = require_consumed
        result = service.execute(proposal, approval)
        effect, lease, token, dispatches = execution_facts(tasks, service, proposal)
        require(dispatches == client.invocations == 1, "One execution did not mean one worker call")
        require(lease.status is LeaseStatus.RELEASED, "Completed worker ownership was not released")
        require(len(service.fences.revocation_digest(token, workspace)) == 64,
                "Released ownership did not retain durable revocation evidence")
        checks = ["durable_permit_precedes_real_worker", "released_owner_gate_is_permanently_revoked"]
        if mode == "heartbeat":
            require(result.task.state is TaskState.COMPLETED and effect.status is EffectStatus.SUCCEEDED,
                    "Heartbeat-maintained worker did not finish successfully")
            require((workspace.root / "addition.py").read_text() == AFTER,
                    "Real delayed worker did not write the exact reviewed content")
            lease_events = store.verify_stream(lease.stream_id)
            heartbeats = [event for event in lease_events if event.event_type == "workspace.lease_heartbeat"]
            require(heartbeats, "Delayed worker did not cause any durable heartbeat")
            initial_expiry = datetime.fromisoformat(lease_events[0].payload["expires_at"])
            last_heartbeat = datetime.fromisoformat(heartbeats[-1].payload["heartbeat_at"])
            require(last_heartbeat >= initial_expiry,
                    "Probe did not renew ownership beyond its original deadline")
            checks.extend(["heartbeat_keeps_delayed_real_worker_owned", "write_after_initial_deadline_uses_renewal"])
        else:
            require(result.status == "rejected" and result.result["code"] == "worker_fenced",
                    "Real worker failed to reject a revoked transport token")
            require(result.task.state is TaskState.FAILED and effect.status is EffectStatus.FAILED,
                    "Revoked worker pre-write rejection was not settled as failure")
            require((workspace.root / "addition.py").read_text() == BEFORE,
                    "Revoked worker changed the target file")
            heartbeats = []
            checks.append("revoked_token_rejected_by_actual_registry_worker")
        return {
            "scenario": mode, "task_id": proposal.task_id, "effect_id": effect.effect_id,
            "owner_id": lease.owner_id, "epoch": lease.epoch, "lease_status": lease.status.value,
            "effect_status": effect.status.value, "durable_dispatches": dispatches,
            "worker_invocations": client.invocations, "durable_heartbeats": len(heartbeats),
            "parent_heartbeat_deliberately_omitted": mode == "stale_token", "checks": checks,
        }


def child_stage(stage, configuration):
    directory = Path(configuration["directory"])
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    artifacts = WorkspaceReviewStore(directory / "private-reviews")
    with SQLiteEventStore(directory / "ledger.sqlite") as store:
        tasks = TaskOrchestrator(store)
        if stage == "produce_lost_ack":
            service, client = build_service(tasks, artifacts, workspace, configuration, mode="lost_ack")
            proposal, approval = prepare(service, configuration["task_id"])
            try:
                service.execute(proposal, approval)
            except TaskExecutionUnknown:
                pass
            else:
                raise RuntimeError("Discarded real-worker acknowledgement was not UNKNOWN")
            effect, lease, _, dispatches = execution_facts(tasks, service, proposal)
            require(effect.status is EffectStatus.UNKNOWN and lease.status is LeaseStatus.UNKNOWN,
                    "Producer did not preserve uncertain effect and owner states")
            require(dispatches == client.invocations == 1, "Lost-ack producer dispatched more than once")
            require((workspace.root / "addition.py").read_text() == AFTER,
                    "Lost-ack producer did not perform a real file write")
            return {
                "pid": os.getpid(), "effect_id": effect.effect_id,
                "owner_id": lease.owner_id, "epoch": lease.epoch,
                "lease_status": lease.status.value, "effect_status": effect.status.value,
                "durable_dispatches": dispatches, "worker_invocations": client.invocations,
            }

        recovery = WorkspaceExecutionRecovery(tasks, artifacts, workspace=workspace)
        report = recovery.recover(configuration["task_id"])
        require(report.effect_status is EffectStatus.UNKNOWN and report.reconciliation_required,
                "Recovery automatically inferred a terminal effect from file content")
        require(report.observation == "after" and report.current_digest == hashlib.sha256(AFTER.encode()).hexdigest(),
                "Recovery did not retain the actual after-image observation")
        lease = recovery.leases.read(workspace.digest)
        require(lease is not None and lease.status is LeaseStatus.REVOKED,
                "Fresh recovery did not revoke the uncertain owner's lease")
        require(report.task.state is TaskState.FAILED, "Recovery silently replayed the failed task")
        checks = ["fresh_process_fences_uncertain_owner", "after_image_is_observation_not_success"]
        effect_stream = "effect:" + report.effect_id
        before = sum(event.event_type == "effect.dispatch_started" for event in store.verify_stream(effect_stream))
        settled = recovery.reconcile(
            configuration["task_id"], outcome="succeeded",
            evidence_reference="probe://host-fixture/verified-real-worker-write",
            actor_id="probe-operator",
        )
        require(settled.effect_status is EffectStatus.RECONCILED_SUCCEEDED,
                "Explicit host evidence did not reconcile the uncertain effect")
        require(settled.task.state is TaskState.FAILED,
                "Reconciliation rewrote the original failed execution history")
        after = sum(event.event_type == "effect.dispatch_started" for event in store.verify_stream(effect_stream))
        require(before == after == 1, "Recovery or reconciliation dispatched the effect again")
        checks.extend(["explicit_operator_evidence_reconciles", "recovery_and_reconciliation_never_redispatch"])
        return {
            "pid": os.getpid(), "effect_id": report.effect_id,
            "owner_id": lease.owner_id, "epoch": lease.epoch, "lease_status": lease.status.value,
            "observed_effect_status": report.effect_status.value, "observation": report.observation,
            "reconciled_effect_status": settled.effect_status.value,
            "durable_dispatches": after, "checks": checks,
        }


def run_stage(stage, configuration):
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).absolute()), "--child", stage],
        input=json.dumps(configuration), text=True, capture_output=True, timeout=60,
        env={"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
    )
    require(result.returncode == 0, f"{stage} host process failed: {result.stderr[-2000:]}")
    return json.loads(result.stdout)


def run_probe(hermes_root, python_executable):
    sha = verify_hermes_checkout(hermes_root)
    scenarios = []
    for mode in ("heartbeat", "lost_ack", "stale_token"):
        with tempfile.TemporaryDirectory(prefix="aetheros-lease-probe-") as temporary:
            directory = Path(temporary)
            project = directory / "project"
            project.mkdir()
            (project / "addition.py").write_text(BEFORE, encoding="utf-8")
            workspace = WorkspaceSpec(project, ("addition.py",), "worker-lease-probe")
            configuration = {
                "directory": str(directory), "workspace": workspace.to_dict(),
                "hermes_root": str(hermes_root), "python": str(python_executable),
                "task_id": "lease-probe-" + mode,
            }
            if mode != "lost_ack":
                scenarios.append(normal_scenario(configuration, mode=mode))
                continue
            produced = run_stage("produce_lost_ack", configuration)
            consumed = run_stage("recover_lost_ack", configuration)
            require(len({os.getpid(), produced["pid"], consumed["pid"]}) == 3,
                    "Interrupted execution recovery did not use fresh host processes")
            require(all(produced[key] == consumed[key] for key in ("effect_id", "owner_id", "epoch")),
                    "Recovery changed the original worker/effect identity")
            checks = ["actual_write_with_lost_ack_is_unknown", *consumed.pop("checks")]
            scenarios.append({
                "scenario": mode, "task_id": configuration["task_id"],
                "producer_pid": produced["pid"], "consumer_pid": consumed.pop("pid"),
                "producer_lease_status": produced["lease_status"],
                "worker_invocations": produced["worker_invocations"],
                **consumed, "checks": checks,
            })
    return {
        "status": "passed", "hermes_commit": sha, "python_version": sys.version.split()[0],
        "scope": "host-owned leases, real worker fencing, and explicit uncertain-effect recovery",
        "host_trust_source": "explicit capability, approval and operator-evidence fixtures",
        "startup_delay_seconds": STARTUP_DELAY_SECONDS, "initial_lease_seconds": LEASE_SECONDS,
        "scenarios": scenarios, "checks_passed": sum(len(item["checks"]) for item in scenarios),
        "worker_invocations": sum(item["worker_invocations"] for item in scenarios),
        "live_provider_calls": 0, "llm_generated_proposal": False,
        "full_hermes_suite_run": False, "automatic_effect_replay": False,
        "os_sandbox_provided": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--child", choices=("produce_lost_ack", "recover_lost_ack"), help=argparse.SUPPRESS)
    arguments = parser.parse_args()
    if arguments.child:
        print(json.dumps(child_stage(arguments.child, json.load(sys.stdin))))
        return 0
    try:
        report = run_probe(arguments.hermes_root.expanduser().resolve(),
                           arguments.python.expanduser().absolute())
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
