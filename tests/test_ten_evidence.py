"""Round-trip real published results and exercise negative controls without Git or inference."""
import copy
import runpy
import unittest

from aetheros.history import path_recount, ten_recount, ten_study
from scripts.aetheros_ten_html import render


class EvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = ten_recount.checked()
        cls.transfer = path_recount.checked()
        cls.independent = runpy.run_path(str(ten_study.PUBLIC/"recount.py"))

    def test_two_distinct_populations(self):
        all_fixes, all_runs = set(), set()
        for transfer, group in enumerate((self.main, self.transfer)):
            catalog, plan, frozen, report = group
            self.assertEqual(len(catalog["tasks"]), 10)
            self.assertEqual([x["case"] for x in frozen["rows"]], plan["schedule"])
            self.assertEqual(report["summary"]["paid_calls"], 0)
            self.assertEqual(report["summary"]["passed"], sum(
                x["status"] == "passed" for x in report["rows"]))
            page = render(*group, transfer=bool(transfer))
            self.assertIn("补充批" if transfer else "主批", page)
            for task in catalog["tasks"]:
                self.assertNotIn(task["fixed"]["commit"], all_fixes)
                all_fixes.add(task["fixed"]["commit"])
                ctl = catalog["controls"][task["key"]]
                for side in ("parent", "fixed"):
                    for r in (ctl["public"][side], *ctl[side]):
                        self.assertNotIn(r["run_id"], all_runs)
                        all_runs.add(r["run_id"])
        self.assertEqual((len(all_fixes), len(all_runs)), (20, 120))

    def test_interruption_is_counted_only_once(self):
        _, _, frozen, report = self.main
        self.assertTrue(report["summary"]["usage_is_lower_bound"])
        self.assertEqual(report["summary"]["pending_requests"], 1)
        self.assertEqual(report["rows"][8]["status"], "interrupted")
        self.assertIsNone(report["grades"][8])
        self.assertNotIn("elapsed_ms", frozen["rows"][8])
        self.assertEqual(report["summary"]["tasks"], 10)

    def test_transfer_rejects_tampered_claims(self):
        def change_trace(plan, frozen, report):
            decision = frozen["rows"][0]["decision"]
            decision["used_trace"] = not decision["used_trace"]

        def mix_groups(plan, frozen, report):
            frozen["plan_sha256"] = self.main[2]["plan_sha256"]

        def promote(plan, frozen, report):
            report["summary"]["passed"] += 1

        def reuse_identity(plan, frozen, report):
            frozen["sessions"]["U01"] = frozen["sessions"]["U02"]

        def change_usage(plan, frozen, report):
            report["rows"][0]["total_tokens"] += 1

        def forge_grade(plan, frozen, report):
            grade = next(g for g in report["grades"] if g)
            grade["tree"] = "0"*40

        for edit in (change_trace, mix_groups, promote, reuse_identity, change_usage, forge_grade):
            with self.subTest(edit=edit.__name__):
                _, plan, frozen, report = copy.deepcopy(self.transfer)
                edit(plan, frozen, report)
                with self.assertRaises(ValueError):
                    self.independent["recount"](plan, None, plan, frozen, report, transfer=True)

    def test_only_random_names_can_differ_in_one_failed_public_observation(self):
        event = [e for e in self.transfer[2]["rows"][-1]["events"] if e["stage"] == "probe"][6]
        study = path_recount.study
        other = study.s._read(study.PUBLIC/"u10-reproduction.json")
        self.assertEqual(path_recount.compare("U10", 7, event, other), "temporary_names_only")
        for key, number in (("U10", 6), ("U09", 7)):
            with self.assertRaises(ValueError):
                path_recount.compare(key, number, event, other)
        with self.assertRaises(ValueError):
            path_recount.compare("U10", 7, dict(event, tree="0"*40), other)
        for before, after in (("Errno 2", "Errno 3"), ("checkpoint.json", "another.json"),
                              ('"double_close":true', '"double_close":false')):
            changed = copy.deepcopy(other)
            rows = changed["examples"]
            rows[2]["actual"] = rows[2]["actual"].replace(before, after)
            changed["observed_sha256"] = study.fingerprint([x["actual"] for x in rows])
            with self.assertRaises(ValueError):
                path_recount.compare("U10", 7, event, changed)
        with self.assertRaises(ValueError):
            path_recount.compare("U10", 7, event, dict(other, observed_sha256="0"*64))
