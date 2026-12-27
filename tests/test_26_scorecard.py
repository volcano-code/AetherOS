"""The public UI gets numbers and short explanations, no prompts or private input rows."""

from unittest import TestCase
from unittest.mock import patch


class Scorecard(TestCase):
    def test_two_download_paths_differ_after_public_success(self):
        from aetheros.history import scorecard as q

        cases = q.challenge()
        self.assertEqual([t["public"]["after"] for t in cases], [0, 0])
        self.assertEqual([t["independent"]["after"] for t in cases], [1, 0])
        self.assertEqual([t["actor"] for t in cases], ["operator", "model"])
        self.assertIsNone(cases[0]["digest"])
        self.assertTrue(cases[1]["restored"])
        self.assertIn("len(items) < 2", cases[0]["patch"])
        self.assertIn("if not items", cases[1]["patch"])

    def test_cannot_relabel_failed_case_as_delivered(self):
        from aetheros.history import scorecard as q

        original = q.load

        def altered(path):
            record = original(path)
            if path.name == "rehearsal.json":
                record["actor"] = "model"
            return record

        with patch.object(q, "load", altered), self.assertRaises(ValueError):
            q.challenge()

    def test_breakdown_computed_from_every_task_no_private_traces(self):
        from aetheros.history import scorecard as q

        d = q.development()
        self.assertEqual(len(d["rows"]), 12)
        self.assertEqual(d["wins"], [1, 1, 10])
        self.assertEqual([d[k] for k in ("net", "recovered", "constrained", "free")], [9, 4, 4, 6])
        self.assertEqual(d["rows"][6]["trace"][-1]["execution"], "public_pass")
        self.assertTrue(d["rows"][6]["recovered"])
        self.assertTrue(d["rows"][8]["wins"][1])
        self.assertEqual(d["rows"][1]["reason"], "ambiguous")
        for forbidden in (
            "request_sha256",
            "observations",
            "response",
            "after",
            "proofs",
            "prompt",
        ):
            self.assertNotIn(forbidden, repr(d))
