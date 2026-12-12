#!/usr/bin/env python3
"""Exercise the real Docker test backend; absent containment is a hard failure.

Host-owned fixtures execute only the admitted python-unittest command. Source
is copied to private immutable snapshots and mounted read-only. The fixture
checks concrete containment properties; it is not a kernel-escape assessment,
full Hermes test suite, live-model benchmark, or claim that arbitrary tests are
truthful. All containers must be confirmed stopped and removed.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import textwrap
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.capabilities import CapabilityRegistry  # noqa: E402
from aetheros.effects import EffectCoordinator, EffectStatus  # noqa: E402
from aetheros.effects.gateway import DispatchDenied  # noqa: E402
from aetheros.harness import HarnessSpec  # noqa: E402
from aetheros.integrations.hermes.source import verify_hermes_checkout  # noqa: E402
from aetheros.integrations.hermes.workspace_client import (  # noqa: E402
    WorkspaceWorkerClient, WorkspaceWorkerConfig,
)
from aetheros.ledger import SQLiteEventStore  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402
from aetheros.security.approval import ApprovalRequest, decide  # noqa: E402
from aetheros.tasks import TaskExecutionError, TaskOrchestrator, TaskState  # noqa: E402
from aetheros.tasks.test_execution import TestExecutionService  # noqa: E402
from aetheros.tasks.workspace import WorkspaceTaskService  # noqa: E402
from aetheros.tasks.workspace_review_store import WorkspaceReviewStore  # noqa: E402
from aetheros.testing.backend import DockerTestBackend, TestBackendResult, TestLimits  # noqa: E402
from aetheros.testing.evidence import TestEvidenceStore  # noqa: E402
from aetheros.testing.snapshot import SnapshotStore  # noqa: E402
from aetheros.workspaces.files import WorkspaceSpec  # noqa: E402

BEFORE = "def add(a, b):\n    return a - b\n"
AFTER = "def add(a, b):\n    return a + b\n"
HOST_ENV_KEY = "AETHEROS_PROBE_HOST_SECRET"
HOST_SENTINEL = "private-host-fixture-not-an-authentication-secret"
OUTPUT_SENTINEL = "PRIVATE_TEST_OUTPUT_EVIDENCE_SENTINEL"
OWNER = "isolated-test-probe-owner"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _write_workspace(directory: Path, name: str, tests: str, *, source: str = AFTER):
    project = directory / name
    (project / "tests").mkdir(parents=True)
    (project / "addition.py").write_text(source, encoding="utf-8")
    (project / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (project / "tests" / "test_contract.py").write_text(tests, encoding="utf-8")
    return WorkspaceSpec(
        project, ("addition.py", "tests/__init__.py", "tests/test_contract.py"), name,
    )


def _containment_tests(secret_file: Path, host_netns: str, listener_port: int) -> str:
    return textwrap.dedent(f"""\
        import errno
        import os
        from pathlib import Path
        import socket
        import sys
        import unittest
        from addition import add

        print('AETHEROS_RUNTIME_PYTHON=' + sys.version.split()[0], flush=True)

        class RuntimeContract(unittest.TestCase):
            def test_exact_source(self):
                self.assertEqual(add(2, 3), 5)

            def test_unprivileged_user(self):
                self.assertNotEqual(os.getuid(), 0)
                status = dict(line.split(':', 1) for line in
                              Path('/proc/self/status').read_text().splitlines())
                self.assertEqual(int(status['CapEff'].strip(), 16), 0)
                self.assertEqual(status['NoNewPrivs'].strip(), '1')

            def test_private_network_namespace(self):
                self.assertNotEqual(os.readlink('/proc/self/ns/net'), {host_netns!r})
                with socket.socket() as client:
                    client.settimeout(0.5)
                    with self.assertRaises(OSError):
                        client.connect(('127.0.0.1', {listener_port!r}))

            def test_host_files_and_control_socket_absent(self):
                self.assertFalse(Path({str(secret_file)!r}).exists())
                self.assertFalse(Path('/var/run/docker.sock').exists())

            def test_host_and_image_environment_absent(self):
                self.assertNotIn({HOST_ENV_KEY!r}, os.environ)
                self.assertNotIn('AETHEROS_IMAGE_ENV_SENTINEL', os.environ)

            def test_snapshot_read_only(self):
                with self.assertRaises(OSError):
                    Path('/workspace/addition.py').write_text('must not be written')

            def test_root_filesystem_read_only(self):
                with self.assertRaises(OSError) as error:
                    Path('/aetheros-rootfs-probe/must-not-exist').write_text('denied')
                self.assertEqual(error.exception.errno, errno.EROFS)

            def test_private_tmp_writable(self):
                target = Path('/tmp/aetheros-private-fixture')
                target.write_text('temporary output')
                self.assertEqual(target.read_text(), 'temporary output')
    """)


def _simple_tests(body: str) -> str:
    return "import unittest\n\nclass Fixture(unittest.TestCase):\n    def test_case(self):\n" + (
        textwrap.indent(textwrap.dedent(body).strip() + "\n", "        ")
    )


def _assert_removed(backend, result) -> None:
    details = canonical_json({
        "status": result.status, "reason": result.reason_code, "container_id": result.container_id,
        "exit_code": result.exit_code, "cleanup_confirmed": result.cleanup_confirmed,
    })
    require(result.termination_confirmed, "Container termination was not confirmed: " + details)
    require(result.cleanup_confirmed, "Container cleanup was not confirmed: " + details)
    require(result.container_id, "Missing concrete container identity")
    # Exact identity only; never remove unrelated containers or alter daemon state.
    inspected = subprocess.run(
        [str(backend.docker_path), "--host", f"unix://{backend.socket_path}",
         "container", "inspect", result.container_id],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=15, check=False,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"},
    )
    require(inspected.returncode != 0, "A completed probe container still exists")
    error = inspected.stderr.decode("utf-8", errors="replace").lower()
    require(result.container_id in error and (
        "no such object:" in error or "no such container:" in error
    ),
            "Container absence could not be independently verified")


def _run_backend_case(directory, snapshots, backend, name, test_source, *, source=AFTER,
                      alter_source_after_snapshot=False):
    workspace = _write_workspace(directory, name, test_source, source=source)
    revision = snapshots.revision_for(workspace)
    snapshot = snapshots.capture(workspace, run_id=str(uuid4()), expected_revision=revision)
    snapshots.validate(snapshot)
    if alter_source_after_snapshot:
        (workspace.root / "addition.py").write_text(BEFORE, encoding="utf-8")
    source_before = (workspace.root / "addition.py").read_bytes()
    result = backend.run(run_id=snapshot.run_id, snapshot_root=snapshot.root)
    _assert_removed(backend, result)
    snapshots.validate(snapshot)
    require((workspace.root / "addition.py").read_bytes() == source_before,
            "Test container changed its source workspace")
    require(result.image_id == backend.image_id, "Result refers to another runtime image")
    require(result.backend_digest == backend.digest, "Result refers to another backend policy")
    require(snapshot.revision == revision, "Snapshot revision changed during execution")
    return workspace, snapshot, result


def _case_report(snapshot, result, checks):
    return {
        "run_id": snapshot.run_id,
        "workspace_digest": snapshot.workspace_digest,
        "snapshot_revision": snapshot.revision,
        "snapshot_digest": snapshot.digest,
        "backend_digest": result.backend_digest,
        "image_id": result.image_id,
        "status": result.status,
        "exit_code": result.exit_code,
        "container_id": result.container_id,
        "termination_confirmed": result.termination_confirmed,
        "cleanup_confirmed": result.cleanup_confirmed,
        "reason_code": result.reason_code,
        "duration_ms": result.duration_ms,
        "stdout_bytes": len(result.stdout.encode("utf-8")),
        "stderr_bytes": len(result.stderr.encode("utf-8")),
        "checks": checks,
    }


class _ObservedBackend:
    """Count real launches and inspect their durable preconditions."""

    def __init__(self, delegate):
        self.delegate = delegate
        self.invocations = 0
        self.before_run = None

    @property
    def descriptor(self):
        return self.delegate.descriptor

    @property
    def digest(self):
        return self.delegate.digest

    def run(self, **kwargs):
        if self.before_run:
            self.before_run()
        self.invocations += 1
        return self.delegate.run(**kwargs)


def _read_evidence_in_child(configuration: dict) -> dict:
    """A fresh process reopens evidence with no usable Docker executable."""
    workspace = WorkspaceSpec.from_dict(configuration["workspace"])
    backend = DockerTestBackend(
        configuration["image_id"], docker_path="/aetheros-no-docker-executable",
    )
    require(not backend.docker_path.exists(), "Historical reader unexpectedly has a Docker binary")
    with SQLiteEventStore(Path(configuration["ledger"])) as store:
        service = TestExecutionService(
            TaskOrchestrator(store), SnapshotStore(Path(configuration["snapshots"])),
            TestEvidenceStore(Path(configuration["evidence"])), backend,
            workspace=workspace, review_store=WorkspaceReviewStore(Path(configuration["reviews"])),
        )
        result = service.read_result(configuration["run_id"])
        require(result.status == "passed" and result.report is not None,
                "Fresh process failed to read the persisted test result")
        return {
            "status": "passed", "pid": os.getpid(), "run_id": result.run_id,
            "evidence_digest": result.evidence_digest,
            "revision": result.report["revision"],
            "harness_digest": result.report["harness_digest"],
            "docker_executable_available": False,
        }


def _reviewed_edit_case(directory, snapshots, backend, hermes_root, python_executable, *,
                        model_prepare=None, test_source=None):
    hermes_commit = verify_hermes_checkout(hermes_root)
    workspace = _write_workspace(
        directory, "reviewed-edit",
        test_source or _simple_tests("from addition import add\nself.assertEqual(add(2, 3), 5)\n"
                      f"print({OUTPUT_SENTINEL!r})"),
        source=BEFORE,
    )
    reviews = WorkspaceReviewStore(directory / "private-reviews")
    evidence = TestEvidenceStore(directory / "private-evidence")
    client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
        hermes_root=hermes_root, python_executable=python_executable,
        workspace=workspace, timeout_seconds=30,
    ))
    capabilities = CapabilityRegistry()
    manifest = workspace.manifest
    capability_digest = "sha256:" + manifest.digest
    capabilities.review(manifest, approval=decide(
        ApprovalRequest("test-probe-capability", OWNER, capability_digest),
        actor_id=OWNER, action_digest=capability_digest, approve=True,
    ))
    capabilities.pin(client.session_id, manifest)
    harness = HarnessSpec(
        "isolated-test-probe", "Review a bounded fix, then review its isolated tests.",
        model_route="offline-fixture-v1" if model_prepare else "approved-default",
    )
    observed = _ObservedBackend(backend)
    ledger = directory / "reviewed-ledger.sqlite"
    with SQLiteEventStore(ledger) as store:
        tasks = TaskOrchestrator(store)
        effects = EffectCoordinator(store)
        edits = WorkspaceTaskService(tasks, client, capabilities, review_store=reviews)
        task = tasks.create_task(user_id=OWNER, goal="Fix addition and verify the exact snapshot",
                                 harness=harness)
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        if model_prepare:
            edit = model_prepare(edits, task.task_id, harness, expires_at)
            require((workspace.root / "addition.py").read_text() == BEFORE
                    and tasks.get_task(task.task_id).state is TaskState.WAITING_APPROVAL,
                    "Model proposal must await approval without editing")
            require(edit.preview.edit.replacement == AFTER, "Unexpected offline fixture")
        else:
            edit = edits.prepare(
                task.task_id, harness=harness, path="addition.py", replacement=AFTER,
                expires_at=expires_at,
            )
        edited = edits.execute(edit, decide(
            edit.approval_request, actor_id=OWNER,
            action_digest=edit.action.action_digest, approve=True,
        ))
        require(edited.task.state is TaskState.COMPLETED
                and (workspace.root / "addition.py").read_text() == AFTER,
                "Real pinned Hermes worker did not apply the approved fix")
        tests = TestExecutionService(
            tasks, snapshots, evidence, observed, workspace=workspace, review_store=reviews,
        )
        proposal = tests.prepare(
            task.task_id, harness=harness,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        require(observed.invocations == 0, "Preparing tests launched a container")
        approval = decide(
            proposal.approval_request, actor_id=OWNER,
            action_digest=proposal.action.action_digest, approve=True,
        )
        tests.record_decision(proposal, approval)
        restored = tests.restore(proposal.run_id)
        require(observed.invocations == 0, "Recording/restoring test approval launched a container")
        require(restored.action.action_digest == proposal.action.action_digest,
                "Restoring test approval changed its exact action")

        def require_consumed():
            effect = effects.get(proposal.action.stream_id, proposal.run_id)
            require(effect is not None and effect.status is EffectStatus.DISPATCH_STARTED,
                    "Container launched before the test permit was consumed")

        observed.before_run = require_consumed
        result = tests.execute(restored, tests.decision(proposal.run_id))
        require(result.status == "passed" and result.report is not None,
                "Reviewed edit-to-test workflow did not pass")
        report = result.report
        backend_result = TestBackendResult.from_dict(report["result"])
        _assert_removed(backend, backend_result)
        require(report["revision"] == proposal.snapshot.revision
                and report["snapshot_digest"] == proposal.snapshot.digest
                and report["harness_digest"] == harness.digest
                and report["backend_digest"] == backend.digest
                and report["action_digest"] == proposal.action.action_digest,
                "Test evidence is not bound to the exact approved inputs")
        require(OUTPUT_SENTINEL in backend_result.stdout,
                "The real test output was not retained in private evidence")
        require(tasks.get_task(task.task_id).state is TaskState.COMPLETED,
                "Testing rewrote the completed source task state")
        require(evidence.load(proposal.run_id, expected_digest=result.evidence_digest).digest
                == result.evidence_digest, "Saved evidence digest did not verify")
        try:
            tests.execute(proposal, approval)
        except (TaskExecutionError, DispatchDenied, ValueError):
            pass
        else:
            raise RuntimeError("Completed test attempt was replayed")
        streams = (
            tasks.stream_id(task.task_id), edit.action.stream_id,
            tests.stream_id(proposal.run_id), proposal.action.stream_id,
        )
        events = [event for stream in streams for event in store.verify_stream(stream)]
        require(OUTPUT_SENTINEL not in "\n".join(canonical_json(event.payload) for event in events),
                "Raw test output entered the Event Ledger")
        edit_dispatches = sum(event.event_type == "effect.dispatch_started"
                              for event in store.verify_stream(edit.action.stream_id))
        test_dispatches = sum(event.event_type == "effect.dispatch_started"
                              for event in store.verify_stream(proposal.action.stream_id))
        require(edit_dispatches == test_dispatches == observed.invocations == 1,
                "One approved workflow caused multiple edit or test dispatches")

    configuration = {
        "workspace": workspace.to_dict(), "image_id": backend.image_id,
        "ledger": str(ledger), "snapshots": str(snapshots.root),
        "evidence": str(evidence.root), "reviews": str(reviews.root),
        "run_id": proposal.run_id,
    }
    config_file = directory / "evidence-reader.json"
    config_file.write_text(json.dumps(configuration), encoding="utf-8")
    config_file.chmod(0o600)
    child = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()),
         "--read-evidence-config", str(config_file)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, timeout=30, check=False,
    )
    require(child.returncode == 0, "Fresh-process evidence reader failed: " + child.stdout[-2000:])
    restored_evidence = json.loads(child.stdout)
    require(restored_evidence["pid"] != os.getpid()
            and restored_evidence["evidence_digest"] == result.evidence_digest
            and restored_evidence["revision"] == proposal.snapshot.revision
            and restored_evidence["harness_digest"] == harness.digest,
            "Fresh-process historical result differs from its original evidence")
    case_checks = [
        "real_hermes_approved_edit_precedes_test_snapshot",
        "test_preparation_and_approval_do_not_launch_a_container",
        "durable_test_permit_consumed_before_real_container",
        "evidence_binds_revision_harness_policy_and_action",
        "private_evidence_retains_output_without_ledger_content",
        "completed_edit_history_is_preserved",
        "completed_test_replay_is_rejected_with_one_dispatch",
        "fresh_process_reads_exact_evidence_without_docker",
        "reviewed_test_container_stopped_and_removed",
    ]
    return {
        **_case_report(proposal.snapshot, backend_result, case_checks),
        "source_task_id": task.task_id, "source_effect_id": edit.action.effect_id,
        "harness_digest": harness.digest, "evidence_digest": result.evidence_digest,
        "hermes_commit": hermes_commit, "edit_dispatches": edit_dispatches,
        "test_dispatches": test_dispatches, "real_backend_invocations": observed.invocations,
        "reader_pid": restored_evidence["pid"], "producer_pid": os.getpid(),
    }


def run_probe(image_id: str, *, docker_path=None, socket_path="/var/run/docker.sock",
              runtime_provenance=None, hermes_root=ROOT / "vendor" / "hermes",
              python_executable=Path(sys.executable)) -> dict:
    backend = DockerTestBackend(image_id, docker_path=docker_path, socket_path=socket_path)
    checks = []
    cases = {}
    runtime_python_version = None
    with tempfile.TemporaryDirectory(prefix="aetheros-isolated-tests-") as temporary:
        directory = Path(temporary)
        snapshots = SnapshotStore(directory / "private-snapshots")
        secret_file = directory / "host-private-sentinel.txt"
        secret_file.write_text(HOST_SENTINEL, encoding="utf-8")
        host_netns = os.readlink("/proc/self/ns/net")
        previous_env = os.environ.get(HOST_ENV_KEY)
        os.environ[HOST_ENV_KEY] = HOST_SENTINEL
        try:
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                tests = _containment_tests(secret_file, host_netns, listener.getsockname()[1])
                workspace, snapshot, result = _run_backend_case(
                    directory, snapshots, backend, "containment", tests,
                    alter_source_after_snapshot=True,
                )
                require(result.status == "passed" and result.exit_code == 0,
                        "Real Docker containment fixture failed: " + result.stderr[-3000:])
                require("Ran 8 tests" in result.stderr, "Containment fixture did not run eight tests")
                versions = [line.removeprefix("AETHEROS_RUNTIME_PYTHON=")
                            for line in result.stdout.splitlines()
                            if line.startswith("AETHEROS_RUNTIME_PYTHON=")]
                require(len(versions) == 1, "Missing exact container Python version")
                runtime_python_version = versions[0]
                require((workspace.root / "addition.py").read_text() == BEFORE,
                        "Snapshot-independence fixture did not change the original source")
                require((snapshot.root / "addition.py").read_text() == AFTER,
                        "Snapshot was not independent of later source changes")
                require(secret_file.read_text() == HOST_SENTINEL, "Host private fixture was modified")
                case_checks = [
                    "real_unittest_command_passes_eight_assertion_groups",
                    "nonroot_and_readonly_source_and_rootfs",
                    "private_network_namespace_cannot_reach_host_listener",
                    "host_secret_and_docker_socket_not_mounted",
                    "host_and_image_environment_cleared",
                    "private_tmpfs_is_writable",
                    "snapshot_is_independent_of_later_source_changes",
                    "runtime_image_policy_and_revision_match",
                    "passed_container_stopped_and_removed",
                ]
                checks.extend(case_checks)
                cases["containment"] = _case_report(snapshot, result, case_checks)

            _, snapshot, result = _run_backend_case(
                directory, snapshots, backend, "failing-test",
                _simple_tests("self.assertEqual(2 + 2, 5)"),
            )
            require(result.status == "failed" and result.exit_code not in (None, 0),
                    "A real assertion failure was not reported as failed")
            require("FAILED (failures=1)" in result.stderr, "Failure fixture was not actually executed")
            case_checks = ["real_assertion_failure_is_failed", "failed_container_stopped_and_removed"]
            checks.extend(case_checks)
            cases["failure"] = _case_report(snapshot, result, case_checks)

            timeout_backend = DockerTestBackend(
                image_id, docker_path=docker_path, socket_path=socket_path,
                limits=replace(TestLimits(), timeout_seconds=3),
            )
            _, snapshot, result = _run_backend_case(
                directory, snapshots, timeout_backend, "timed-test",
                _simple_tests("import time\nprint('timeout-fixture-started', flush=True)\ntime.sleep(30)"),
            )
            require(result.status == "timed_out", "Slow test was not terminated by its deadline")
            require("timeout-fixture-started" in result.stdout,
                    "The timeout fixture did not actually start inside the container")
            case_checks = ["wall_time_limit_enforced", "timed_out_container_stopped_and_removed"]
            checks.extend(case_checks)
            cases["timeout"] = _case_report(snapshot, result, case_checks)

            output_backend = DockerTestBackend(
                image_id, docker_path=docker_path, socket_path=socket_path,
                limits=replace(TestLimits(), output_bytes=4096),
            )
            _, snapshot, result = _run_backend_case(
                directory, snapshots, output_backend, "noisy-test",
                _simple_tests("import sys, time\nfor _ in range(128):\n"
                              "    sys.stdout.write('x' * 8192)\n    sys.stdout.flush()\n"
                              "time.sleep(30)"),
            )
            require(result.status == "output_limit", "Oversized test output was not terminated")
            require(len(result.stdout.encode()) + len(result.stderr.encode()) <= 4096,
                    "Captured output exceeded its admitted byte budget")
            case_checks = ["combined_output_limit_enforced", "noisy_container_stopped_and_removed"]
            checks.extend(case_checks)
            cases["output_limit"] = _case_report(snapshot, result, case_checks)

            reviewed = _reviewed_edit_case(
                directory, snapshots, backend, hermes_root, python_executable,
            )
            checks.extend(reviewed["checks"])
            cases["reviewed_edit_to_tests"] = reviewed
        finally:
            if previous_env is None:
                os.environ.pop(HOST_ENV_KEY, None)
            else:
                os.environ[HOST_ENV_KEY] = previous_env

    return {
        "status": "passed",
        "scope": "real Docker containment of immutable source snapshots and fixed unittest command",
        "python_version": sys.version.split()[0],
        "runtime_python_version": runtime_python_version,
        "hermes_commit": cases["reviewed_edit_to_tests"]["hermes_commit"],
        "image_id": image_id,
        "runtime_provenance": runtime_provenance,
        "backend_digest": backend.digest,
        "checks_passed": len(checks),
        "checks": checks,
        "cases": cases,
        "live_provider_calls": 0,
        "llm_generated_proposal": False,
        "full_hermes_suite_run": False,
        "kernel_escape_testing": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-id", help="Already provisioned immutable local Docker image ID")
    parser.add_argument("--runtime-provenance", type=Path,
                        help="CI provisioner JSON containing base RepoDigest and image_id")
    parser.add_argument("--docker", type=Path)
    parser.add_argument("--socket", default="/var/run/docker.sock")
    parser.add_argument("--hermes-root", type=Path, default=ROOT / "vendor" / "hermes")
    parser.add_argument("--python", type=Path, default=Path(sys.executable),
                        help="Separately provisioned pinned-Hermes worker interpreter")
    parser.add_argument("--read-evidence-config", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    try:
        if arguments.read_evidence_config:
            report = _read_evidence_in_child(json.loads(
                arguments.read_evidence_config.read_text(encoding="utf-8"),
            ))
            print(json.dumps(report, indent=2))
            return 0
        provenance = None
        if arguments.runtime_provenance:
            provenance = json.loads(arguments.runtime_provenance.read_text(encoding="utf-8"))
        image_id = arguments.image_id or (provenance or {}).get("image_id")
        require(bool(image_id), "An immutable local runtime image ID is required")
        if provenance is not None:
            require(provenance["image_id"] == image_id, "Image ID disagrees with runtime provenance")
        report = run_probe(
            image_id, docker_path=arguments.docker, socket_path=arguments.socket,
            runtime_provenance=provenance,
            hermes_root=arguments.hermes_root.expanduser().resolve(),
            python_executable=arguments.python.expanduser().absolute(),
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
