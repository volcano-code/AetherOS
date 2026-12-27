"""Prompt and timing accounting are separate from real-user evidence and repair scores."""

from copy import deepcopy
from unittest import TestCase


class Interview(TestCase):
    def test_missing_evidence_is_visible_and_no_model_history_is_silently_reused(self):
        from aetheros.history import interviews as drill

        for key in drill.CARDS:
            before = drill.prompt(key, None)
            after = drill.prompt(key, "第一次答复")
            self.assertNotIn("第一次答复", before["context"])
            self.assertIn("第一次答复", after["context"])
            self.assertNotIn(drill.CARDS[key][1], before["context"])
            self.assertIn(drill.CARDS[key][1], after["context"])
            self.assertNotEqual(before, after)

    def test_time_limits_and_receipt_binding_are_checked_independently(self):
        from aetheros.history import interviews as drill

        row = dict(elapsed_ms=1400, turns=[dict(elapsed_ms=700), dict(elapsed_ms=600)])
        self.assertTrue(drill.on_time(row))
        self.assertFalse(drill.on_time(dict(row, elapsed_ms=90001)))
        for bad in (dict(row, elapsed_ms=999), dict(row, turns=row["turns"][:1])):
            with self.assertRaises(ValueError):
                drill.on_time(deepcopy(bad))

    def test_verified_practice_never_scores_a_candidate_as_a_real_participant(self):
        from aetheros.history import interviews
        from aetheros.history.twenty import load
        from aetheros.history.scorecard import EV

        folder = EV / "interviews"
        rows = {k: load(folder / (k + ".json")) for k in interviews.CARDS}
        view = interviews.catalog(rows, interviews.SNAPSHOT)
        self.assertEqual([v["key"] for v in view], ["A1", "A2", "B1", "B2"])
        self.assertEqual(sum(v["tokens"] for v in view), 2607)
        for k, v in zip(rows, view, strict=True):
            self.assertNotIn("response", str(v))
            self.assertNotIn("participants", v)
            self.assertEqual(interviews.verify(k, rows[k])["elapsed_ms"], v["elapsed_ms"])
        with self.assertRaises(ValueError):
            interviews.catalog(rows, "0" * 64)
        with self.assertRaises(ValueError):
            interviews.catalog(dict(rows, B2=rows["A2"]), interviews.SNAPSHOT)
        rows["B1"]["turns"][-1]["response"] = "improved"
        with self.assertRaises(ValueError):
            interviews.verify("B1", rows["B1"])
