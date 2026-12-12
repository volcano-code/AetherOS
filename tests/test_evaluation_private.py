"""Synthetic regression tests for private fixture execution. No holdout access."""

import ast
from dataclasses import replace
import hashlib
import unittest

from aetheros.evaluation import TASKS, Task, grade
from aetheros.evaluation.catalog import Examples, driver
from aetheros.evaluation.oracle import _grade_snapshot
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import BackendUnavailable, DockerTestBackend


class CaptureDriver(DockerTestBackend):
    """Record the frozen driver, never execute candidates on the host."""

    def run(self, *, run_id, snapshot_root):
        self.script = (snapshot_root / "tests/test_contract.py").read_text(encoding="utf-8")
        raise BackendUnavailable()


class PrivateDriverTests(unittest.TestCase):
    def setUp(self):
        self.backend = CaptureDriver("sha256:" + "1" * 64)
        self.task = Task(
            "throwaway", "Synthetic access check.", "marked_function",
            "def marked_function(value):\n    return None\n",
            "def marked_function(value):\n    return False\n",
            "def marked_function(value):\n    return 'EXPECTED_MARKER'\n",
            "def marked_function(value):\n    return 'EXPECTED_' + 'MARKER'\n",
            Examples.of((("DEVELOPMENT_MARKER",), "EXPECTED_MARKER")), ("synthetic",),
            Examples.of((("INDEPENDENT_MARKER",), "EXPECTED_MARKER")),
        )

    def test_private_runner_argv_contains_only_interpreter_flags_and_descriptor_numbers(self):
        for suite in ("independent", "development"):
            with self.subTest(suite=suite):
                result = _grade_snapshot(self.task, self.task.reference, self.backend, suite)
                self.assertEqual(result.status, "blocked")
                script = self.backend.script
                self.assertNotIn("EXPECTED_MARKER", script)
                self.assertNotIn(self.task.reference, script)
                self.assertNotIn("INDEPENDENT_MARKER" if suite == "development"
                                 else "DEVELOPMENT_MARKER", script)
                # A container's process arguments are also observable on the host.
                tree = ast.parse(script)
                calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
                         and ast.unparse(n.func) == "subprocess.Popen"]
                self.assertEqual(len(calls), 1)
                self.assertEqual(ast.unparse(calls[0].args[0]),
                                 "[sys.executable, '-I', '-B', '-', str(request_fd), str(result_fd)]")
                expected = script if suite == "development" else canonical_json(
                    {"driver": script, "expected": self.task.independent.outcomes},
                )
                self.assertEqual(result.suite_sha256, hashlib.sha256(expected.encode()).hexdigest())

    def test_independent_answers_are_host_only_and_bind_the_grade(self):
        original = _grade_snapshot(self.task, self.task.before, self.backend, "independent")
        script = self.backend.script
        other = replace(self.task, independent=replace(self.task.independent, outcomes=("false",)))
        changed = _grade_snapshot(other, other.before, self.backend, "independent")
        self.assertEqual(self.backend.script, script)
        self.assertNotEqual(original.suite_sha256, changed.suite_sha256)

    def test_public_suite_bytes_and_manifest_remain_unchanged(self):
        task = TASKS["config"]
        for suite, digest in (("independent", "oracle_sha256"), ("development", "dev_sha256")):
            result = grade(task, task.reference, self.backend, suite=suite)
            self.assertEqual(self.backend.script, driver(task, suite))
            self.assertEqual(result.suite_sha256, task.manifest()[digest])
