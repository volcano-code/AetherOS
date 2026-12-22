"""Offline pilot grades. The full Git and Docker replay is deliberately separate."""

from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aetheros.history import humanize_contract as h
from aetheros.ledger.models import canonical_json


class HumanizeContractTests(unittest.TestCase):
    def test_nonoverlapping_probes_and_host_only_answers(self):
        inputs, old, expected = zip(*h.CASES)
        self.assertEqual(len(inputs), len(set(inputs)))
        self.assertFalse(set(inputs) & set(h.PROBES))
        self.assertFalse(
            set(inputs)
            & {1, 2.0, 4 / 3, 5 / 6, "7", "8.9", "ten", None, 1 / 3, 1.5, 0.3, 0.333, "nan", "-inf"}
        )
        self.assertNotIn(expected[0], h.independent_driver())
        self.assertNotIn(old[0], h.independent_driver())
        self.assertEqual(h.independent_grade(list(old), original=True), 7)
        self.assertEqual(h.independent_grade(list(expected), original=False), 12)
        self.assertEqual(h.independent_grade([None, *expected[1:]], original=False), 11)
        with self.assertRaisesRegex(ValueError, "original"):
            h.independent_grade(list(expected), original=True)
        for invalid in (list(old[:-1]), [*old, "x"], [False, *old[1:]], {}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                h.independent_grade(invalid, original=False)

    def test_fix_that_misses_numeric_strings_is_rejected(self):
        # A repair restricted to non-string inputs passes all upstream test_fractional
        # rows, but still formats negative numeric strings with two signs.
        partial = [before if isinstance(x, str) else after for x, before, after in h.CASES]
        self.assertEqual(h.independent_grade(partial, original=False), 10)

    def test_wrong_or_unconfirmed_container_is_not_a_score(self):
        files = {
            h.TARGET: b"x = 1\n",
            "tests/__init__.py": b"",
            "tests/test_pilot.py": b"# fixture\n",
        }
        for changes in (
            dict(status="unknown"),
            dict(oom_killed=True),
            dict(exit_code=1),
            dict(run_id="other"),
            dict(backend_digest="other"),
            dict(image_id="other"),
        ):
            with self.subTest(changes=changes):

                def run(*, run_id, snapshot_root):
                    self.assertTrue((snapshot_root / h.TARGET).exists())
                    row = dict(
                        run_id=run_id,
                        status="passed",
                        oom_killed=False,
                        exit_code=0,
                        image_id="fixed",
                        backend_digest="pinned",
                    )
                    return SimpleNamespace(**(row | changes))

                backend = SimpleNamespace(run=run, image_id="fixed", digest="pinned")
                with self.assertRaisesRegex(ValueError, "isolated_driver"):
                    h.isolated(backend, files)

    def test_suite_fingerprint_covers_driver_and_host_only_truth(self):
        actual = h.contract()
        self.assertEqual(set(actual), {"development", "independent"})
        for value in actual.values():
            self.assertRegex(value, "^[0-9a-f]{64}$")
        with patch.object(h, "CASES", ((*h.CASES[0][:2], "wrong"), *h.CASES[1:])):
            self.assertNotEqual(actual["independent"], h.contract()["independent"])
            self.assertEqual(actual["development"], h.contract()["development"])
        with patch.object(h, "DRIVER", h.DRIVER + "# change"):
            self.assertNotEqual(actual["development"], h.contract()["development"])

    def test_invalid_suite_and_changed_baseline_stop_before_running(self):
        with patch.object(h, "snapshot_files") as lookup, patch.object(h, "isolated") as execute:
            with self.assertRaisesRegex(ValueError, "suite"):
                h.run_suite(Path("."), b"bad", "typo")
            lookup.assert_not_called()
            lookup.return_value = {h.TARGET: b"original"}
            with self.assertRaisesRegex(ValueError, "original"):
                h.run_suite(Path("."), b"bad", "independent", original=True)
            execute.assert_not_called()

    def test_independent_snapshot_excludes_pytest_and_returns_only_aggregate(self):
        values = [x[2] for x in h.CASES]
        raw = canonical_json(values) + "\n"
        files = {h.TARGET: b"original", "upstream.py": b"hidden"}
        result = SimpleNamespace(stdout=raw, duration_ms=15, run_id="test")
        with (
            patch.object(h, "snapshot_files", side_effect=lambda *_: files.copy()),
            patch.object(h, "isolated", return_value=(result, "revision")) as execute,
        ):
            receipt = h.run_suite(Path("."), b"candidate", "independent")
            backend, sandbox = execute.call_args.args
            self.assertEqual(backend.image_id, h.TEST_IMAGE)
            self.assertNotIn("upstream.py", sandbox)
            self.assertNotIn(b"pytest", sandbox["tests/test_pilot.py"])
            self.assertEqual(sandbox[h.TARGET], b"candidate")
            self.assertEqual((receipt["matched"], receipt["total"]), (12, 12))
            self.assertEqual(receipt["observed_sha256"], sha256(raw.encode()).hexdigest())
            self.assertNotIn(values[0], str(receipt))
            for wrong in ("[]\n", raw + raw, " " + raw):
                result.stdout = wrong
                with self.assertRaises(ValueError):
                    h.run_suite(Path("."), b"candidate", "independent")

    def test_real_collection_digest_and_malformed_outcomes(self):
        calls = [[f"upstream.py::test_fractional[{i}]", "passed"] for i in range(20)]
        calls[1][-1] = "failed"
        data = dict(pytest="9.2.0", python="3.12.16", errors=[], calls=calls, exit=1, observed=[])
        with self.assertRaisesRegex(ValueError, "nodeids"):
            h.upstream_grade(data)
        digest = sha256(json.dumps(sorted(n for n, _ in calls)).encode()).hexdigest()
        with patch.object(h, "COLLECTION", digest):
            self.assertEqual(h.upstream_grade(data)["passed"], 19)
            for changes in (
                dict(exit=0),
                dict(exit=True),
                dict(errors=["setup"]),
                dict(calls=[[n, "skipped"] for n, _ in calls]),
                dict(calls=[calls[0]] * 20),
                dict(calls=calls[:-1]),
            ):
                with self.subTest(changes=changes), self.assertRaises(ValueError):
                    h.upstream_grade(data | changes)
