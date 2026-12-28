"""Check both the fixed reference diagnostic and the development denominator."""

import unittest
from aetheros.history import atomic_score as score


class Report(unittest.TestCase):
    def test_reference(self):
        reference = score.read(score.EV / "reference.json")
        score.check_reference(reference)
        self.assertEqual(reference["accepted"], 20)
        with self.assertRaises(ValueError):
            score.check_reference(dict(reference, accepted=24))

    def test_focus_is_a_separate_cohort(self):
        experiment = score.focus_study
        batch = score.read(experiment.EV / "frozen.json")
        report = score.read(experiment.EV / "report.json")
        self.assertEqual(report["totals"]["attempts"], 20)
        score.verify(batch, report, experiment)
        with self.assertRaises(ValueError):
            score.verify(batch, report)

    def test_auxiliary_location_is_never_primary(self):
        t = dict(path="b.py", parent="1", symbol="adjust", lines=[10])
        cite = dict(path="b.py", revision="1", symbol="adjust", start=10)
        loc = dict(choice=0, probes=[dict(sites=dict(A=dict(cite, path="a.py"), B=cite))])
        self.assertEqual(score.target_site(t, loc), "B")
        self.assertFalse(score.blind.located(t, loc))
        self.assertIsNone(score.target_site(dict(t, parent="2"), loc))

    def test_locked_batch(self):
        batch = score.read(score.EV / "frozen.json")
        report = score.read(score.EV / "report.json")
        self.assertEqual(len(report["tasks"]), 24)
        score.verify(batch, report)
        with self.assertRaises(ValueError):
            score.verify(batch, dict(report, totals=dict(report["totals"], executed=999)))
        batch["records"]["F01"]["attempts"].pop()
        batch["seal"] = score.fingerprint(batch["records"])
        with self.assertRaises(ValueError):
            score.verify(batch, report)
