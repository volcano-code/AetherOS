"""Synthetic records only. Never include these in a participant count."""

import csv
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from scripts import aetheros_followthrough as follow

END = date(2026, 5, 15)


def sample(n=1, **updates):
    row = dict.fromkeys(follow.FIELDS, "")
    row.update(
        sequence=str(n),
        ticket=f"test{n:04d}",
        user="tester01",
        project="project1",
        version="c" * 40,
        baseline="a" * 40,
        patch="b" * 64,
        received="2026-04-01",
        adopted="2026-04-02",
        day7="2026-04-09",
        day30="2026-05-02",
        reason="supported",
        elapsed_minutes="120",
        help_minutes="3",
    )
    for key in follow.FLAGS:
        row[key] = (
            "yes"
            if key
            in {
                "consent",
                "in_scope",
                "approved",
                "reproduced",
                "independent_prepared",
                "independent_pass",
                "regression_pass",
            }
            else "no"
        )
    return dict(row, **updates)


class AdoptionTests(TestCase):
    def test_empty_is_unmeasured(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "trial"
            follow.prepare(path)
            with (path / "formal.csv").open() as f:
                rows = csv.DictReader(f)
                self.assertEqual(rows.fieldnames, follow.FIELDS)
                self.assertIsNone(follow.summarize(rows, END, True)["stable_rate"])
            with self.assertRaises(FileExistsError):
                follow.prepare(path)

    def test_pending_in_denominator(self):
        r = sample(day7="", day30="")
        v = follow.summarize([r], date(2026, 4, 4))
        self.assertEqual((v["pending"], v["in_scope"], v["stable"]), (1, 1, 0))
        self.assertEqual(follow.summarize([r], END)["unsolved"], 1)

    def test_adoption_and_reopen(self):
        self.assertEqual(follow.summarize([sample()], END)["stable"], 1)
        for key in (
            "manual_edit",
            "reopened",
            "rolled_back",
            "lost",
            "related_regression",
            "severe_incident",
        ):
            v = follow.summarize([sample(**{key: "yes"})], END)
            self.assertEqual(v["stable"], 0)
            self.assertEqual(v["pause"], key == "severe_incident")

    def test_no_shortcut(self):
        for key in (
            "day7",
            "day30",
            "patch",
            "regression_pass",
            "approved",
            "independent_pass",
            "reproduced",
            "manual_edit",
            "help_minutes",
        ):
            self.assertEqual(follow.summarize([sample(**{key: ""})], END)["stable"], 0)
        self.assertEqual(
            follow.summarize([sample(adopted="2026-04-12", day7="", day30="")], END)["stable"], 0
        )

    def test_invalid_order_or_identity(self):
        for rows in (
            [sample(2)],
            [sample(), sample(2, ticket="test0001")],
            [sample(day30="2026-05-01")],
            [sample(consent="no")],
            [sample(user="a@b.com")],
            [sample(day30="2026-05-20")],
            [sample(), sample(2, version="d" * 40)],
        ):
            with self.assertRaises(ValueError):
                follow.summarize(rows, END, True)

    def test_windows_do_not_drop_failures(self):
        rows = [sample(1, in_scope="no", reason="language")] + [
            sample(n, manual_edit="yes" if n <= 51 else "no") for n in range(2, 102)
        ]
        v = follow.summarize(rows, END, True)
        self.assertEqual(v["in_scope"], 100)
        self.assertEqual(v["coverage"], 100 / 101)
        self.assertEqual([w["stable"] for w in v["windows"]], [0, 50])
        self.assertLess(v["descriptive_wilson_lower"], 0.5)
        with self.assertRaises(ValueError):
            follow.summarize(rows + [sample(102)], END, True)
