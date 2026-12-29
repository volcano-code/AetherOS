"""Supplemental public API checks reuse the exact sealed B candidate, in a new process."""

from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_package as app


class Package(TestCase):
    @classmethod
    def setUpClass(cls):
        _, _, cls.record, cls.task, cls.ctrl = app.inputs()
        cls.data = app.trial.read(app.TARGET)

    def check(self, data, ctrl=None):
        return app.summarize(data, self.task, self.ctrl if ctrl is None else ctrl, self.record)

    def test_original_suite_not_counted_as_reproduction(self):
        results = app.replay()
        for version in app.REVISIONS:
            self.assertEqual(results["upstream"][version], {"total": 1, "failed": []})
        t = results["package"]
        self.assertEqual(t["candidate"], t["reference"])
        self.assertEqual(t["reference"], {"total": 13, "failed": []})
        self.assertEqual(t["parent"]["failed"], [0, 1, 2, 4, 5, 6, 12])

    def test_fails_closed_on_different_package_and_old_or_missing_collections(self):
        for change in ("collection", "source", "suite", "missing", "reused"):
            data = deepcopy(self.data)
            g = data["collections"]["package"]
            row = g["runs"]["candidate"]
            if change == "missing":
                del data["collections"]["upstream"]
            elif change == "reused":
                row["run"] = g["runs"]["reference"]["run"]
            elif change == "suite":
                g["plan"]["suite"] = app.UPSTREAM
            else:
                row[change] = "0" * 64
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(data)

    def test_no_other_held_order_or_loss_of_falsy_types(self):
        ctrl = deepcopy(self.ctrl)
        ctrl["after"][4][1] = False
        self.assertEqual(self.ctrl["after"][4][1], False)
        self.assertIsNot(self.ctrl["after"][4][1], False)
        with self.assertRaises(ValueError):
            self.check(self.data, ctrl)
        ctrl = deepcopy(self.ctrl)
        ctrl["hidden"].reverse()
        with self.assertRaises(ValueError):
            self.check(self.data, ctrl)
