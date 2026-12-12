"""Host-side grading contracts. The Docker probe exercises the actual candidates."""

from dataclasses import replace
import hashlib
import json
import unittest
from uuid import uuid4

from aetheros.evaluation import DEVELOPMENT_CODES, TASKS, check_development, grade
from aetheros.evaluation.catalog import driver
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import BackendUnavailable, DockerTestBackend, TestBackendResult


IMAGE = "sha256:" + "6" * 64


def observed(stdout, failed=False, **changes):
    run_id = str(uuid4())
    result = TestBackendResult(
        run_id, "failed" if failed else "passed", int(failed), stdout, "PRIVATE",
        "5" * 64, "aetheros-test-" + run_id, IMAGE, "f" * 64, True, True,
        "command_failed" if failed else "command_completed", 75,
    )
    return replace(result, **changes)


class OfflineBackend(DockerTestBackend):
    """Capture the actual read-only test inputs; run no candidate on the host."""

    def run(self, *, run_id, snapshot_root):
        self.files = {f.relative_to(snapshot_root).as_posix(): f.read_text()
                      for f in snapshot_root.rglob("*") if f.is_file()}
        raise BackendUnavailable()


class IsolatedObservations(DockerTestBackend):
    """Substitute the external execution, preserving snapshot creation and checks."""

    stale = False
    tamper = False

    def run(self, *, run_id, snapshot_root):
        if self.tamper:
            path = snapshot_root / "solution.py"
            path.chmod(0o600)
            path.write_text("pass")
        raw = canonical_json({"case": "config:independent:1", "values": [False, 0, "", 42, 1]})
        result = observed(raw + "\n", backend_digest=self.digest)
        if self.stale:
            return result
        return replace(result, run_id=run_id, container_name="aetheros-test-" + run_id)


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.task = TASKS["config"]

    def development(self, values, failed=False, **changes):
        raw = canonical_json({"case": "config:development:1", "values": values}) + "\n"
        return check_development(self.task, observed(raw, failed, **changes))

    def test_explicit_false_and_zero_cannot_be_confused(self):
        # Python equality would accept 0 in place of False and vice versa.
        correct = self.development([False, 0, "default"])
        self.assertEqual((correct.status, correct.matched, correct.total), ("passed", 3, 3))
        wrong = self.development([0, False, "default"], failed=True)
        self.assertEqual((wrong.status, wrong.matched), ("failed", 1))
        self.assertNotIn("PRIVATE", json.dumps(wrong.to_dict()))

    def test_only_verified_development_mismatches_generate_bounded_feedback(self):
        wrong = self.development([True, "PRIVATE_INJECTION", "default"], failed=True)
        self.assertEqual(wrong.feedback_codes, ("config_explicit_false", "config_preserve_zero"))
        self.assertNotIn("PRIVATE_INJECTION", json.dumps(wrong.to_dict()))
        for other in (
            self.development([False, 0, "default"]),
            self.development([True, 2, "default"]),
            self.development([True, 1, 4], failed=True, oom_killed=True),
            grade(self.task, self.task.first, IsolatedObservations(IMAGE)),
        ):
            self.assertEqual(other.feedback_codes, ())

    def test_developer_feedback_belongs_to_its_case_and_never_uses_raw_text(self):
        for slug, values, expected in (
            ("pagination", [[[1, 2], 2], [[3, 4], 4]], "pagination_end_cursor"),
            ("config", [False, 9, "default"], "config_preserve_zero"),
            ("timezone", [["b", "a"]], "timezone_instant_order"),
        ):
            raw = canonical_json({"case": slug + ":development:1", "values": values}) + "\n"
            report = check_development(TASKS[slug], observed(raw, failed=True))
            self.assertEqual(report.feedback_codes, (expected,))
            self.assertIn(expected, DEVELOPMENT_CODES)

    def test_worker_and_host_must_agree_before_repair(self):
        self.assertEqual(self.development([True, 1, "default"]).status, "invalid")
        self.assertEqual(self.development([False, 0, "default"], failed=True).status, "invalid")
        self.assertEqual(self.development([True, 1, "default"], failed=True,
                                         exit_code=2).status, "invalid")

    def test_plain_logs_no_tests_wrong_suite_and_malformed_records_are_not_evidence(self):
        for raw in (
            "", "OK\n", "Ran 0 tests in 0.000s\nOK\n", "AssertionError\nFAILED (failures=1)",
            '{"case":"config:development:1","values":[]}\n',
            '{"case":"config:development:1","values":[true,1]}\n',
            '{"case":"config:independent:1","values":[false,0,"default"]}\n',
            '{"case":"config:development:1","values":[],"values":[false,0,"default"]}\n',
            '{"case":"config:development:1","values":[false,0,"default"],"ok":true}\n',
            '{"case":"config:development:1","values":[NaN,0,"default"]}\n',
            "[" * 1500, "A" * 20000,
        ):
            with self.subTest(raw=raw[:30]):
                result = check_development(self.task, observed(raw))
                self.assertEqual(result.status, "invalid")
                self.assertIsNone(result.matched)

    def test_timeout_oom_and_unknown_cannot_trigger_repair(self):
        for changes in (
            dict(status="timed_out", reason_code="deadline_exceeded"),
            dict(status="output_limit", reason_code="output_limit_exceeded"),
            dict(status="unknown", reason_code="cleanup_unconfirmed", cleanup_confirmed=False),
            dict(oom_killed=True),
        ):
            with self.subTest(changes=changes):
                result = self.development([True, 1, 4], failed=True, **changes)
                self.assertEqual(result.status, "blocked")
                self.assertIsNone(result.matched)

    def test_manifest_is_bound_to_code_and_dev_driver_without_disclosing_grading_material(self):
        self.assertEqual(set(TASKS), {"config", "pagination", "timezone"})
        for task in TASKS.values():
            manifest = task.manifest()
            self.assertEqual(manifest["split"], "development")
            self.assertEqual(manifest["writable"], ["solution.py"])
            self.assertEqual(manifest["source_sha256"], hashlib.sha256(task.before.encode()).hexdigest())
            self.assertEqual(manifest["dev_sha256"], hashlib.sha256(task.dev_tests.encode()).hexdigest())
            self.assertNotIn(json.dumps(task.reference), json.dumps(manifest))
            self.assertNotEqual(task.first, task.before)
            self.assertNotEqual(task.reference, task.equivalent)
            self.assertNotIn("independent", task.dev_tests)
            self.assertNotIn(task.reference, task.dev_tests)

    def test_unavailable_backend_never_falls_back_to_host_and_never_sees_an_answer_key(self):
        backend = OfflineBackend(IMAGE)
        result = grade(self.task, self.task.first, backend)
        self.assertEqual(result.status, "blocked")
        self.assertEqual(set(backend.files), {"solution.py", "tests/test_contract.py", "tests/__init__.py"})
        self.assertEqual(backend.files["solution.py"], self.task.first)
        driver = backend.files["tests/test_contract.py"]
        self.assertNotEqual(driver, self.task.dev_tests)
        self.assertIn("config:independent:1", driver)
        self.assertNotIn(self.task.reference, driver)
        self.assertNotIn(self.task.equivalent, driver)
        self.assertNotIn("config:development:1", driver)

    def test_successful_container_does_not_decide_the_independent_score(self):
        backend = IsolatedObservations(IMAGE)
        report = grade(self.task, self.task.before, backend)
        self.assertEqual((report.status, report.matched, report.total), ("failed", 4, 5))
        self.assertEqual(report.source_sha256, hashlib.sha256(self.task.before.encode()).hexdigest())
        self.assertEqual(report.suite_sha256, self.task.manifest()["oracle_sha256"])

    def test_changing_only_the_independent_answer_key_never_changes_either_driver(self):
        examples = replace(self.task.independent, outcomes=('"PRIVATE"',) * 5)
        altered = replace(self.task, independent=examples)
        for suite in ("development", "independent"):
            self.assertEqual(driver(self.task, suite), driver(altered, suite))
        self.assertNotEqual(altered.manifest()["oracle_sha256"], self.task.manifest()["oracle_sha256"])

    def test_detached_run_and_altered_snapshot_never_release_a_grade(self):
        backend = IsolatedObservations(IMAGE)
        backend.stale = True
        report = grade(self.task, self.task.first, backend)
        self.assertEqual((report.status, report.reason), ("blocked", "unbound_result"))
        backend.stale = False
        backend.tamper = True
        report = grade(self.task, self.task.first, backend)
        self.assertEqual((report.status, report.reason), ("blocked", "snapshot_unverified"))
        self.assertIsNone(report.matched)

    def test_non_catalogue_task_or_unreviewed_suite_cannot_run(self):
        backend = OfflineBackend(IMAGE)
        with self.assertRaises(ValueError):
            grade(replace(self.task, slug="../../invalid"), "pass", backend)
        with self.assertRaises(ValueError):
            grade(self.task, "pass", backend, suite="anything")
        with self.assertRaises(ValueError):
            grade(self.task, "x" * 20000, backend)
        self.assertFalse(hasattr(backend, "files"))
