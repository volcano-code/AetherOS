"""Evidence must follow the proposal that actually ran, including after a static rejection."""

from copy import deepcopy
from unittest import TestCase

from aetheros.workbench.autopilot import Ticket


def observation(value, path=(2, 3), kind="value"):
    return dict(
        value=[kind, value], events=[[i, "line", ""] for i in path] + [[path[-1], "return", ""]]
    )


def sample():
    return dict(
        ticket=Ticket(
            "round totals", [[0], [1], [2]], [["value", 0], ["value", 1], ["value", 2]], []
        ),
        sites={"A": dict(path="bill.py", symbol="bill", start=18, revision="f" * 40)},
        before=[observation(0), observation(0), observation(0)],
        patch="a" * 64,
        program="def bill(x):\n    total=x+1\n    return total",
        edits=[dict(at="A4", new="x+1")],
        after=[observation("TypeError", kind="error"), observation(1), observation(4)],
    )


class Feedback(TestCase):
    def test_regressions_and_passed_inputs_bound_to_exact_evidence(self):
        from aetheros.workbench import repair_feedback as f

        args = sample()
        record = f.capture(**args)
        self.assertEqual(record["broken"], [0, 2])
        self.assertEqual(record["regressed"], [0])
        self.assertEqual(record["passing"], [1])
        self.assertEqual(record["repaired"], [1])
        self.assertEqual(record["cases"][0]["line"], 3)
        self.assertEqual(record["cases"][0]["exception"], "TypeError")
        self.assertTrue(record["cases"][0]["path"])
        self.assertNotIn("TypeError", str(f.public_summary(record).get("raw")))
        f.validate(record, **args)
        for name in ("patch", "after", "ticket", "program", "sites", "edits", "before"):
            changed = deepcopy(args)
            if name == "patch":
                changed[name] = "c" * 64
            elif name == "program":
                changed[name] += "\n"
            elif name == "ticket":
                changed[name].expected[2][1] = 4
            elif name == "sites":
                changed[name]["A"]["start"] += 1
            elif name == "edits":
                changed[name][0]["new"] = "x-1"
            else:
                changed[name][0] = observation(999)
            with self.subTest(name=name), self.assertRaises(ValueError):
                f.validate(record, **changed)
        tampered = deepcopy(record)
        tampered["regressed"] = []
        with self.assertRaises(ValueError):
            f.validate(tampered, **args)

    def test_error_site_and_changed_values_survive_byte_budget(self):
        from aetheros.workbench import repair_feedback as f

        args = sample()
        args["after"][0]["events"] = [[2, "exception", "TypeError"], [3, "return", ""]]
        args["ticket"].inputs[0] = ["值" * 4000]
        args["after"][2]["value"][1] = "x" * 9000 + "1"
        args["ticket"].expected[2][1] = "x" * 9000 + "2"
        record = f.capture(**args)
        self.assertEqual(record["cases"][0]["line"], 2)
        text = f.explain(record)
        self.assertLessEqual(len(text.encode()), 1800)
        for piece in ("TypeError", "line 2", "expected", "x+1", "regressed", "passing", "9000"):
            self.assertIn(piece, text)
        self.assertNotIn("值" * 400, str(f.public_summary(record)))
        self.assertNotIn("TypeError", str(f.public_summary(record)))
        self.assertNotIn("x+1", str(f.public_summary(record)))

    def test_path_and_behaviour_detect_distinct_kinds_of_repetition(self):
        from aetheros.workbench import repair_feedback as f

        a = sample()
        x = f.capture(**a)
        a["program"] = a["program"].replace("x+1", "(x + 1)")
        y = f.capture(**a)
        self.assertEqual(f.progress([x], y), "same_ast")
        a["program"] = a["program"].replace("x + 1", "1+x")
        y = f.capture(**a)
        self.assertEqual(f.progress([x], y), "same_execution")
        a["after"][0] = observation("TypeError", (2,), kind="error")
        z = f.capture(**a)
        self.assertEqual(f.progress([x], z), "same_output")
        a["after"][0] = observation(0)
        self.assertEqual(f.progress([x], f.capture(**a)), "fewer_failures")
        a["after"][2] = observation(2)
        self.assertEqual(f.progress([x], f.capture(**a)), "public_pass")
        a["after"] = a["after"][:2]
        with self.assertRaises(ValueError):
            f.capture(**a)

    def test_real_initial_failures_require_actual_executions(self):
        from aetheros.history import recovery_cases as h

        result = h.check_archive()
        self.assertEqual([x["first_run"] for x in result["original"].values()], [1, 1, 2])
        self.assertEqual(list(result["guided"]), ["E01", "E03", "E06", "E07"])
        self.assertEqual(result["original"]["E05"]["regressed"], [2])
        self.assertEqual(result["guided"]["E06"]["broken"], [1])

    def test_published_receipts_include_all_observations_and_reject_substitution(self):
        from aetheros.history import recovery_cases as h

        data = h.published()
        self.assertEqual(len(h.verify(data)), 64)
        data["original"]["E05"]["paths"] = data["guided"]["E06"]["paths"]
        with self.assertRaises(ValueError):
            h.verify(data)
