"""Offline checks for the ComfyUI job output-count contract."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aetheros.history import contract, jobs_contract as jobs
from aetheros.ledger.models import canonical_json


def observation(rows):
    return canonical_json(rows) + "\n"


class JobsContractTests(unittest.TestCase):
    def test_pinned_suites_and_reproduced_defect(self):
        self.assertEqual(jobs.contract(), {
            "development": "25bc4bf9f3cb37eaa4d5d7456cbb4f3c8881e5f5dc524c7f237da3a77dc0fde8",
            "independent": "f70d312374885fd7a11524e91b8e6409bcdee3053c24c079b3b8ba18370b20b7",
        })
        for suite, total in (("development", 4), ("independent", 7)):
            parent = observation(jobs.expected(suite, True))
            self.assertEqual(jobs.assess(parent, suite, True)["matched"], 2)
            after = observation(jobs.expected(suite, False))
            self.assertEqual(jobs.assess(after, suite, False)["matched"], total)
            with self.assertRaisesRegex(ValueError, "baseline"):
                jobs.assess(after, suite, True)

    def test_wrong_counts_and_changed_preview_do_not_match(self):
        rows = jobs.expected("independent", False)
        # A list-valued animated flag must not produce a counted output.
        rows[1][0] += 1
        # Keep first fallback in insertion order, not lexical node order.
        rows[3][1] = {"filename": "later.mp4", "nodeId": "a", "mediaType": "video"}
        # A later output must win over a temporary thumbnail.
        rows[4][1] = {"type": "temp", "nodeId": "a", "mediaType": "images"}
        self.assertEqual(jobs.assess(observation(rows), "independent", False)["matched"], 4)

    def test_truncated_duplicate_or_noncanonical_results_not_accepted(self):
        rows = jobs.expected("development", True)
        text = observation(rows)
        for invalid in (observation(rows[:-1]), text + text, text + " ",
                        text.replace('"nodeId":"2"', '"nodeId":"a","nodeId":"2"')):
            with self.assertRaises(ValueError):
                jobs.assess(invalid, "development", False)
        rows[0][0] = False  # Not the integer 0, even though Python compares them equal.
        with self.assertRaisesRegex(ValueError, "baseline"):
            jobs.assess(observation(rows), "development", True)

    def test_only_target_and_selected_driver_are_staged(self):
        with patch.object(contract, "DockerTestBackend") as backend:
            instance = backend.return_value
            instance.digest = "a" * 64

            def observe(*, run_id, snapshot_root):
                files = {p.relative_to(snapshot_root).as_posix(): p.read_bytes()
                         for p in snapshot_root.rglob("*") if p.is_file()}
                self.assertEqual(files, {
                    jobs.TARGET: b"pass\n", "tests/__init__.py": b"",
                    "tests/test_contract.py": jobs.driver("development").encode(),
                })
                return SimpleNamespace(
                    run_id=run_id, image_id=jobs.TEST_IMAGE, backend_digest=instance.digest,
                    oom_killed=False, exit_code=0, status="passed", cleanup_confirmed=True,
                    termination_confirmed=True, duration_ms=10,
                    stdout=observation(jobs.expected("development", False)),
                )

            instance.run.side_effect = observe
            result = jobs.run_suite(b"pass\n", "development")
            self.assertEqual((result["suite"], result["matched"]), ("development", 4))
            self.assertEqual(result["backend_digest"], instance.digest)
            self.assertEqual(len(result["revision"]), 64)
            backend.assert_called_once_with(jobs.TEST_IMAGE)

    def test_bad_parents_and_target_paths_never_launch(self):
        with patch.object(contract, "DockerTestBackend") as backend:
            with self.assertRaisesRegex(ValueError, "module"):
                jobs.run_suite(b"pass\n", "development", original=True)
            for target in ("tests/test_contract.py", "/a/b.py", "../jobs.py", "x/__init__.py"):
                with self.assertRaisesRegex(ValueError, "target"):
                    contract.run_module(b"", target, "", jobs.TEST_IMAGE)
            backend.assert_not_called()
