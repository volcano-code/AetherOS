"""The chart must keep the two unsuccessful development tasks in the all-task denominator."""

from copy import deepcopy
import unittest

from scripts.aetheros_candidate import replay


class Timings(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"id": f"E{i + 1:02d}", "submitted": i not in [1, 9], "ms": 5} for i in range(12)
        ]
        self.synthetic = {}
        for n, mode in enumerate(("cold", "documents", "memory")):
            self.synthetic[mode] = {
                "wall": [i + n for i in range(1, 13)],
                "elapsed": {"p50": 6.5 + n, "p95": 12 + n, "total": 78 + 12 * n},
                "estimated": {"p50": 11.5 + n, "p95": 17 + n, "total": 138 + 12 * n},
                "review": {"p50": 6.5 + n, "p95": 12 + n, "total": 66 + 10 * n},
                "review_estimated": {"p50": 11.5 + n, "p95": 17 + n, "total": 116 + 10 * n},
            }

    def test_duration_including_prior_model_time_is_an_estimate(self):
        self.assertEqual(replay.check_times(self.synthetic, self.rows), 36)
        for field in ("elapsed", "estimated", "review", "review_estimated"):
            for value in ("p50", "p95", "total"):
                changed = deepcopy(self.synthetic)
                changed["documents"][field][value] += 1
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    replay.check_times(changed, self.rows)

    def test_no_skipping_failed_jobs_or_substituting_another_cohort(self):
        for key in ("cold", "documents", "memory"):
            changed = deepcopy(self.synthetic)
            changed[key]["wall"].pop(1)
            with self.assertRaises(ValueError):
                replay.check_times(changed, self.rows)
        self.rows[1]["submitted"] = True
        with self.assertRaises(ValueError):
            replay.check_times(self.synthetic, self.rows)
