"""Show the only failed native retry without promoting it to an accepted proposal."""

from copy import deepcopy
from unittest import TestCase

from aetheros.history import closeout
from scripts.aetheros_candidate import replay


class NativeTimes(TestCase):
    def test_original_proposal_test_failure_and_failed_revision_stay_separate(self):
        rows = closeout.native()["rows"]
        timelines = closeout.native_times(rows)
        self.assertEqual(len(timelines), 6)
        second = timelines["N02"]
        self.assertEqual([v["outcome"] for v in second], ["review", "failed", "invalid"])
        self.assertEqual([v["waiting_ms"] for v in second], [0, 785, 1823])
        self.assertEqual(second[0]["stages"][1]["elapsed_ms"], 11751)
        for row in rows:
            records = timelines[row["id"]]
            replay.check_native_times(records, row)
            for stage in records:
                self.assertEqual(
                    set(stage), {"action", "outcome", "elapsed_ms", "waiting_ms", "stages"}
                )
        for changed in [second[:-1], list(reversed(second)), deepcopy(second)]:
            if len(changed) == 3 and changed[0]["action"] == "deliver":
                changed[2]["outcome"] = "review"
            with self.assertRaises(ValueError):
                replay.check_native_times(changed, rows[1])
        second[0]["stages"][1]["elapsed_ms"] = 999999
        with self.assertRaises(ValueError):
            replay.check_native_times(second, rows[1])
