"""Transport fault injection; real pinned registry evidence is a separate probe."""

from contextlib import contextmanager
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.effects.gateway import Outcome, content_digest
from aetheros.integrations.hermes.source import (
    EXPECTED_HERMES_SHA, HermesSourceError, verify_hermes_checkout,
)
from aetheros.integrations.hermes.workspace_client import (
    WORKSPACE_PROTOCOL,
    WorkspaceWorkerClient,
    WorkspaceWorkerConfig,
    WorkspaceWorkerError,
    classify_workspace_result,
    parse_protocol_json,
)
from aetheros.workspaces.files import ScopedWorkspace, WorkspaceSpec
from aetheros.workspaces.fencing import WorkspaceFenceStore


RESPONSE_SETUP = r'''
import hashlib, json, os, sys, time
from pathlib import Path
request = json.load(sys.stdin)
edit = request["arguments"]["edit"]
result = {
    "status": "applied", "path": edit["path"],
    "before_digest": edit["expected_sha256"],
    "after_digest": hashlib.sha256(edit["replacement"].encode("utf-8")).hexdigest(),
    "workspace_digest": request["arguments"]["workspace_digest"],
}
response = {
    "protocol": request["protocol"], "request_id": request["request_id"],
    "session_id": request["session_id"],
    "hermes_commit": "f7e2898aaefc8f967dbf7345e3999a65672fe60e",
    "schema_digest": request["schema_digest"],
    "arguments_digest": request["arguments_digest"],
    "fence_digest": request["fence_digest"], "result": result,
}
'''


class WorkspaceClientTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.workspace_root = self.root / "workspace"
        self.workspace_root.mkdir()
        self.target = self.workspace_root / "note.txt"
        self.target.write_text("before\n", encoding="utf-8")
        self.spec = WorkspaceSpec(self.workspace_root, ("note.txt",), "workspace-client-test")
        self.hermes_root = self.root / "hermes"
        (self.hermes_root / "tools").mkdir(parents=True)
        (self.hermes_root / "tools" / "registry.py").write_text("# test fixture\n")
        self.config = WorkspaceWorkerConfig(
            self.hermes_root, Path(sys.executable), self.spec, timeout_seconds=2,
        )
        self.client = WorkspaceWorkerClient(self.config)
        preview = ScopedWorkspace(self.spec).preview("note.txt", "after\n")
        self.arguments = {"workspace_digest": self.spec.digest, "edit": preview.edit.to_dict()}
        self.fences = WorkspaceFenceStore(self.root / "private-fences")
        self.fence = self.fences.new_token(
            self.spec, effect_id=str(uuid4()), action_digest="sha256:" + "a" * 64,
            arguments_digest=content_digest(self.arguments), owner_id=str(uuid4()), epoch=1,
        )
        self.fences.issue(self.fence, self.spec)

    def tearDown(self):
        self.temporary.cleanup()

    @contextmanager
    def worker(self, behavior: str, *, setup: bool = True):
        """Replace the internal launch command, not production pin checks.

        This external fake protocol peer does not test Hermes. No public
        configuration flag can disable verification in the production worker.
        """
        script = self.root / "protocol_peer.py"
        script.write_text((RESPONSE_SETUP if setup else "") + behavior, encoding="utf-8")
        with patch.object(self.client, "_command", return_value=[sys.executable, "-I", "-B", str(script)]):
            yield

    def test_one_correlated_response_preserves_confirmed_result(self):
        with self.worker("print(json.dumps(response))\n"):
            result = self.client.invoke(self.arguments, fence=self.fence)
        self.assertEqual(result["after_digest"], hashlib.sha256(b"after\n").hexdigest())
        self.assertEqual(classify_workspace_result(result), Outcome.SUCCEEDED)
        self.assertEqual(self.target.read_text(), "before\n")  # protocol peer has no handler

    def test_private_request_excludes_host_authority_and_environment_secrets(self):
        behavior = r'''
assert set(request) == {
    "protocol", "request_id", "session_id", "hermes_root", "workspace",
    "schema_digest", "arguments_digest", "arguments", "fence", "fence_digest",
}
for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AETHEROS_LEDGER", "PYTHONPATH"):
    assert key not in os.environ
assert os.environ["HERMES_HOME"].startswith(os.environ["TMPDIR"])
assert Path.cwd() == Path(os.environ["TMPDIR"])
print(json.dumps(response))
'''
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "do-not-forward", "ANTHROPIC_API_KEY": "do-not-forward",
            "AETHEROS_LEDGER": "private.sqlite", "PYTHONPATH": "untrusted-module-path",
        }), self.worker(behavior):
            self.client.invoke(self.arguments, fence=self.fence)

    def test_response_must_match_every_identity_and_content_digest(self):
        mutations = (
            'response["protocol"] = "other"',
            'response["request_id"] = "other"',
            'response["session_id"] = "other"',
            'response["hermes_commit"] = "0" * 40',
            'response["schema_digest"] = "0" * 64',
            'response["arguments_digest"] = "0" * 64',
            'response["fence_digest"] = "0" * 64',
            'response.pop("fence_digest")',
            'result["workspace_digest"] = "0" * 64',
            'result["path"] = "another.txt"',
            'result["before_digest"] = "0" * 64',
            'result["after_digest"] = "0" * 64',
            'result["extra"] = "unrecognized"',
            'response["extra"] = "unrecognized"',
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation), self.worker(mutation + "\nprint(json.dumps(response))\n"):
                with self.assertRaises(WorkspaceWorkerError):
                    self.client.invoke(self.arguments, fence=self.fence)

    def test_known_rejection_requires_scoped_closed_evidence(self):
        behavior = '''
response["result"] = {
    "status": "rejected", "code": "stale_revision",
    "workspace_digest": request["arguments"]["workspace_digest"],
}
print(json.dumps(response))
'''
        with self.worker(behavior):
            result = self.client.invoke(self.arguments, fence=self.fence)
        self.assertEqual(classify_workspace_result(result), Outcome.FAILED)
        self.assertEqual(self.target.read_text(), "before\n")

    def test_generic_errors_unknown_status_and_malformed_failure_are_not_confirmed(self):
        results = (
            {"error": "network problem"},
            {"status": "unknown", "code": "workspace_unconfirmed"},
            {"status": "rejected", "code": "invented", "workspace_digest": self.spec.digest},
            {"status": "rejected", "code": "stale_revision"},
            {"status": "rejected", "code": "stale_revision", "workspace_digest": "0" * 64},
            {"status": "applied"},
            "tool returned a string",
        )
        for result in results:
            with self.subTest(result=result):
                behavior = "response['result'] = " + repr(result) + "\nprint(json.dumps(response))\n"
                with self.worker(behavior), self.assertRaises(WorkspaceWorkerError):
                    self.client.invoke(self.arguments, fence=self.fence)

    def test_invalid_multiple_and_duplicate_json_responses_are_rejected(self):
        behaviors = (
            "print('not json')\n",
            "print(json.dumps(response)); print(json.dumps(response))\n",
            "text = json.dumps(response); print(text[:-1] + ',\"request_id\":\"duplicate\"}')\n",
            "sys.stdout.buffer.write(b'\\xff')\n",
            "print('NaN')\n",
            "print('[]')\n",
        )
        for behavior in behaviors:
            with self.subTest(behavior=behavior), self.worker(behavior):
                with self.assertRaises(WorkspaceWorkerError):
                    self.client.invoke(self.arguments, fence=self.fence)

    def test_nonzero_exit_and_stderr_do_not_leak_exception_text(self):
        behavior = "print('PRIVATE_TOOL_SECRET', file=sys.stderr)\nprint(json.dumps(response))\nsys.exit(7)\n"
        with self.worker(behavior), self.assertRaises(WorkspaceWorkerError) as raised:
            self.client.invoke(self.arguments, fence=self.fence)
        self.assertNotIn("PRIVATE_TOOL_SECRET", str(raised.exception))

    def test_oversized_stdout_or_stderr_stops_worker_without_unbounded_capture(self):
        for fd in (1, 2):
            with self.subTest(fd=fd), self.worker(
                f"while True: os.write({fd}, b'x' * 8192)\n",
            ):
                started = time.monotonic()
                with self.assertRaises(WorkspaceWorkerError):
                    self.client.invoke(self.arguments, fence=self.fence)
                self.assertLess(time.monotonic() - started, 3)

    def test_timeout_after_file_change_does_not_retry_and_reaps_worker(self):
        self.client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            self.hermes_root, Path(sys.executable), self.spec, timeout_seconds=0.4,
        ))
        behavior = '''
root = Path(request["workspace"]["root"])
(root / "worker.pid").write_text(str(os.getpid()))
(root / "note.txt").write_text("applied before lost response\\n")
time.sleep(60)
'''
        with self.worker(behavior), self.assertRaises(WorkspaceWorkerError):
            self.client.invoke(self.arguments, fence=self.fence)
        self.assertEqual(self.target.read_text(), "applied before lost response\n")
        pid = int((self.workspace_root / "worker.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_timeout_kills_descendant_that_keeps_protocol_pipe_open(self):
        self.client = WorkspaceWorkerClient(WorkspaceWorkerConfig(
            self.hermes_root, Path(sys.executable), self.spec, timeout_seconds=0.5,
        ))
        behavior = '''
import subprocess
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
Path(request["workspace"]["root"], "child.pid").write_text(str(child.pid))
print(json.dumps(response), flush=True)
sys.exit(0)
'''
        with self.worker(behavior), self.assertRaises(WorkspaceWorkerError):
            self.client.invoke(self.arguments, fence=self.fence)
        pid = int((self.workspace_root / "child.pid").read_text())
        # Linux may retain an orphan zombie briefly until init reaps it; neither
        # an absent process nor a zombie can keep executing or mutate the file.
        status = Path(f"/proc/{pid}/stat")
        for _ in range(20):
            if not status.exists() or status.read_text().split()[2] == "Z":
                break
            time.sleep(0.01)
        self.assertTrue(not status.exists() or status.read_text().split()[2] == "Z")

    def test_invalid_action_never_launches_worker(self):
        invalid = dict(self.arguments, workspace_digest="0" * 64)
        with patch.object(self.client, "_exchange") as exchange:
            with self.assertRaises(WorkspaceWorkerError):
                self.client.invoke(invalid, fence=self.fence)
            exchange.assert_not_called()

    def test_real_worker_refuses_unreviewed_source_before_any_file_change(self):
        subprocess.run(["git", "init", "--quiet", str(self.hermes_root)], check=True)
        subprocess.run(["git", "-C", str(self.hermes_root), "add", "tools/registry.py"], check=True)
        subprocess.run([
            "git", "-C", str(self.hermes_root), "-c", "user.name=Test",
            "-c", "user.email=test@example.invalid", "commit", "--quiet", "-m", "fixture",
        ], check=True)
        with self.assertRaises(WorkspaceWorkerError):
            self.client.invoke(self.arguments, fence=self.fence)
        self.assertEqual(self.target.read_text(), "before\n")

    def test_missing_or_mismatched_fence_never_launches_worker(self):
        with patch.object(self.client, "_exchange") as exchange:
            with self.assertRaises(TypeError):
                self.client.invoke(self.arguments)
            for fence in (
                None,
                replace(self.fence, workspace_digest="0" * 64),
                replace(self.fence, arguments_digest="0" * 64),
            ):
                with self.subTest(fence=fence), self.assertRaises(WorkspaceWorkerError):
                    self.client.invoke(self.arguments, fence=fence)
            exchange.assert_not_called()

    def test_failed_prelaunch_heartbeat_never_starts_worker(self):
        def heartbeat():
            raise RuntimeError("PRIVATE_LEASE_DETAILS")

        with patch("aetheros.integrations.hermes.workspace_client.subprocess.Popen") as launch:
            with self.assertRaises(WorkspaceWorkerError) as raised:
                self.client.invoke(self.arguments, fence=self.fence, heartbeat=heartbeat)
            launch.assert_not_called()
        self.assertNotIn("PRIVATE_LEASE_DETAILS", str(raised.exception))

    def test_failed_heartbeat_kills_worker_and_descendant(self):
        behavior = r'''
import subprocess
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
root = Path(request["workspace"]["root"])
(root / "parent.pid").write_text(str(os.getpid()))
(root / "child.pid").write_text(str(child.pid))
time.sleep(60)
'''
        child_path = self.workspace_root / "child.pid"
        calls = []

        def heartbeat():
            calls.append(time.monotonic())
            if child_path.exists():
                raise RuntimeError("ownership lost")

        with self.worker(behavior), self.assertRaises(WorkspaceWorkerError):
            self.client.invoke(self.arguments, fence=self.fence, heartbeat=heartbeat)
        self.assertGreaterEqual(len(calls), 2)
        pid = int((self.workspace_root / "parent.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        child_pid = int(child_path.read_text())
        status = Path(f"/proc/{child_pid}/stat")
        for _ in range(20):
            if not status.exists() or status.read_text().split()[2] == "Z":
                break
            time.sleep(0.01)
        self.assertTrue(not status.exists() or status.read_text().split()[2] == "Z")
        self.assertEqual(self.target.read_text(), "before\n")

    def test_heartbeat_continues_after_worker_closes_output_pipes(self):
        behavior = r'''
root = Path(request["workspace"]["root"])
(root / "parent.pid").write_text(str(os.getpid()))
os.close(1)
os.close(2)
time.sleep(0.4)
(root / "closed-pipes.marker").write_text("still alive")
time.sleep(60)
'''
        marker = self.workspace_root / "closed-pipes.marker"
        observed = []

        def heartbeat():
            if marker.exists():
                observed.append(True)
                raise RuntimeError("ownership lost after EOF")

        with self.worker(behavior), self.assertRaises(WorkspaceWorkerError):
            self.client.invoke(self.arguments, fence=self.fence, heartbeat=heartbeat)
        self.assertEqual(observed, [True])
        pid = int((self.workspace_root / "parent.pid").read_text())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_configuration_rejects_unbounded_timeouts(self):
        for timeout in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                WorkspaceWorkerConfig(self.hermes_root, Path(sys.executable), self.spec, timeout)

    def test_configuration_preserves_virtual_environment_executable_symlink(self):
        executable = self.root / "venv-python"
        executable.symlink_to(Path(sys.executable).resolve())
        config = WorkspaceWorkerConfig(self.hermes_root, executable, self.spec)
        self.assertEqual(config.python_executable, executable.absolute())
        self.assertNotEqual(config.python_executable, executable.resolve())


class WorkspaceProtocolTests(unittest.TestCase):
    def test_worker_bootstrap_does_not_expose_host_site_packages_to_child(self):
        package = Path(__file__).resolve().parents[1] / "aetheros"
        with tempfile.TemporaryDirectory() as temporary:
            installed = Path(temporary) / "host-site-packages"
            copied = installed / "aetheros"
            shutil.copytree(package, copied, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            (installed / "host_only_dependency.py").write_text(
                "raise RuntimeError('host dependency must not be imported')\n",
            )
            worker = copied / "integrations" / "hermes" / "workspace_worker.py"
            code = (
                "import importlib.util, pathlib, runpy, sys; "
                "runpy.run_path(sys.argv[1], run_name='worker_bootstrap_test'); "
                "assert sys.argv[2] not in sys.path; "
                "assert importlib.util.find_spec('host_only_dependency') is None; "
                "assert pathlib.Path(sys.modules['aetheros'].__file__).parent "
                "== pathlib.Path(sys.argv[2]) / 'aetheros'"
            )
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(worker), str(installed)],
                cwd=temporary, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_parser_rejects_duplicate_fields_at_all_levels_and_nonfinite_numbers(self):
        for value in (b'{"a":1,"a":2}', b'{"nested":{"a":1,"a":2}}', b'NaN', b'Infinity'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_protocol_json(value)

    def test_result_classifier_is_conservative_for_unstructured_or_incomplete_values(self):
        values = (None, "success", {"status": "applied"}, {"status": "rejected"},
                  {"error": "failure"}, {"status": "unknown"})
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(classify_workspace_result(value), Outcome.UNKNOWN)

    def test_verifier_rejects_wrong_pin_and_dirty_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tools").mkdir()
            (root / "tools" / "registry.py").write_text("# fixture")
            outputs = (("0" * 40, ""), (EXPECTED_HERMES_SHA, " M tools/registry.py"))
            for sha, changes in outputs:
                with self.subTest(sha=sha, changes=changes):
                    responses = [subprocess.CompletedProcess([], 0, sha, ""),
                                 subprocess.CompletedProcess([], 0, changes, "")]
                    with patch("aetheros.integrations.hermes.source.subprocess.run", side_effect=responses):
                        with self.assertRaises(HermesSourceError):
                            verify_hermes_checkout(root)

    def test_protocol_version_is_explicit(self):
        self.assertEqual(WORKSPACE_PROTOCOL, "aetheros.workspace.v2")


if __name__ == "__main__":
    unittest.main()
