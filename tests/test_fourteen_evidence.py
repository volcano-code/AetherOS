"""No-Docker checks over the published R4-14 evidence and its counterfactual arm."""

from copy import deepcopy
import json
import unittest

from aetheros.history import fourteen as run, fourteen_score as score


def load(name):
    return json.loads((run.EV / (name + ".json")).read_bytes())


class PairedEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = load("plan")
        cls.frozen = load("frozen")
        cls.control = load("ablation")
        cls.grades = load("grades")

    def check(self, frozen=None, grades=None, control=None):
        return score.report(
            self.plan, frozen or self.frozen, control or self.control, grades or self.grades
        )

    def test_complete_paired_recount(self):
        result = self.check()
        score.same(result, load("report"))
        for arm, totals in result["totals"].items():
            self.assertEqual(totals["tasks"], 12)
            self.assertEqual(totals["calls"], 0 if arm == score.CONTROL else 12)
            self.assertEqual(
                totals["passed"], totals["selected_model_pass"] + totals["selected_grammar_pass"]
            )
            self.assertLessEqual(totals["executions"], 12 * run.BUDGET)

    def test_omission_and_incompatible_session(self):
        for action in ("omit", "session", "wrong_arm", "turn"):
            f = deepcopy(self.frozen)
            r = f["batch"]["r32"]
            if action == "omit":
                r["runs"].pop("G01")
            elif action == "session":
                r["session"]["removed"] = False
            elif action == "wrong_arm":
                r["session"]["arm"] = "q8"
            else:
                r["runs"]["G01"]["turn"]["response"] = "{}"
            with self.subTest(action=action), self.assertRaises(ValueError):
                score.check(self.plan, f, self.control)

    def test_reject_duplicate_candidates_and_swapped_origin(self):
        for action in ("duplicate", "origin", "decision", "failures"):
            c = deepcopy(self.control)
            row = c["runs"]["G01"]
            first = row["attempts"][0]
            if action == "duplicate":
                row["attempts"][1]["ast"] = first["ast"]
            if action == "origin":
                first["origin"] = "model"
            if action == "decision":
                row["selected"] = 99
            if action == "failures":
                first["failed"].append(321)
            with self.subTest(action=action), self.assertRaises(ValueError):
                score.check(self.plan, self.frozen, c)

    def test_no_partial_grades(self):
        for action in ("missing", "extra", "partial", "seal"):
            g = deepcopy(self.grades)
            tests = g["results"]["q8"]
            key = next(iter(tests))
            if action == "missing":
                tests.pop(key)
            if action == "extra":
                tests["fake"] = []
            if action == "partial":
                tests[key].pop()
            if action == "seal":
                g["seal"] = "0" * 64
            with self.subTest(action=action), self.assertRaises(ValueError):
                self.check(grades=g)

    def test_public_success_is_not_independent_credit(self):
        g = deepcopy(self.grades)
        results = self.check()
        key = next(k for k, r in results["outcomes"].items() if r["q8"]["passed"])
        g["results"]["q8"][key][0] = ["error", "UnexpectedFailure"]
        revised = self.check(grades=g)
        before = results["totals"]["q8"]
        after = revised["totals"]["q8"]
        self.assertEqual(after["passed"], before["passed"] - 1)
        self.assertEqual(after["public_pass"], before["public_pass"])
