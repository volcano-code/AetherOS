"""Resolve only bounded constant dependencies and preserve function-relative traces."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from aetheros.workbench import causal_context as context, execution_context  # noqa: E402
from test_r5_edit import fixture  # noqa: E402

EXECUTE = __name__ == "__main__" and "--execute" in sys.argv
LEVEL = """def level(value):
    for (n, tag), (end, other) in TIERS:
        if value <= end:
            break
    return tag"""
TABLE = """LABELS = ("a", "b", "c")
BOUNDS = [(10 ** i, s) for i, s in enumerate(LABELS)]
TIERS = list(zip(BOUNDS, BOUNDS[1:]))
OTHER = run_on_import()
"""
ORIENT = """def orient(k):
    return INVERSE[k]"""


def lookup(body, code=LEVEL, extra=None):
    repo, _ = fixture({"lib.py": body + "\n" + code + "\n", **(extra or {})})
    return context.resolve(repo, code)


class Tables(unittest.TestCase):
    def test_minimal_transitive_dependencies_without_importing_the_module(self):
        data = lookup(TABLE)
        self.assertEqual(data.receipt()["lines"], [1, 2, 3])
        self.assertNotIn("run_on_import", data.prefix)
        self.assertNotIn("LABELS", str(data.receipt()))
        self.assertNotEqual(data.receipt(), lookup(TABLE.replace("10 **", "2 **")).receipt())
        self.assertEqual(
            data.receipt(), lookup(TABLE.replace("run_on_import", "side_effect")).receipt()
        )
        self.assertEqual(
            lookup(TABLE.replace("TIERS =", "TIERS: list =")).receipt()["lines"], [1, 2, 3]
        )

    def test_reject_ambiguous_rebound_or_executable_expressions(self):
        for bad in [
            TABLE + "TIERS = []\n",
            TABLE + "renamed = TIERS\nother = renamed\nother.clear()\n",
            TABLE + "TIERS[0][1] = 7\n",
            TABLE + "TIERS[1].extend([])\n",
            TABLE + "try:\n    pass\nexcept ValueError as TIERS:\n    pass\n",
            TABLE + "match value:\n    case [TIERS]:\n        pass\n",
            TABLE + "BOUNDS.append(4)\n",
            TABLE + "TIERS[1] = 5\n",
            TABLE + "def f():\n    global TIERS\n    TIERS = [7]\n",
            TABLE + "from arbitrary import *\n",
            TABLE + "from library import zip\n",
            TABLE.replace("zip(", "user("),
            TABLE.replace("10 ** i", "10 ** 9999"),
            TABLE.replace("10 ** i", "user.f(i)"),
            TABLE.replace("10 ** i", "10 ** s"),
            TABLE.replace("enumerate(LABELS)", "enumerate(read())"),
            "TIERS = VALUE\nVALUE = [0]\n",
            "TIERS = [x for x in range(1000000)]\n",
            "TIERS = [1] * 200000000\n",
            "TIERS = (lambda: 5)()\n",
            "TIERS = TIERS\n",
        ]:
            with self.subTest(case=bad[:72]):
                self.assertEqual(lookup(bad).prefix, "")
        self.assertEqual(lookup(TABLE, extra={"twin.py": LEVEL + "\n"}).prefix, "")
        self.assertEqual(lookup(TABLE.replace("LABELS", "_units")).prefix, "")
        self.assertEqual(lookup(TABLE, "def helper():\n    return 3").prefix, "")

    def test_reject_oversize_inputs_and_disallow_late_shadowing(self):
        for body in [
            "TIERS = [" + ",".join(["0"] * 257) + "]",
            "TIERS = [" + ",".join([repr("a" * 128)] * 80) + "]",
            "\n".join(["X0 = []", *(f"X{i + 1} = X{i}" for i in range(14)), "TIERS = X14"]),
            "TIERS = [x for x in [y for y in [1,2]]]",
            TABLE + "def zip(a,b):\n    return ((1,2),)",
        ]:
            self.assertEqual(lookup(body).prefix, "")

    def test_refuse_incomplete_closure_and_merge_only_same_module_functions(self):
        second = "def get_level(v):\n    return level(v)"
        repo, _ = fixture({"tab.py": TABLE + LEVEL + "\n" + second + "\n"})
        program = second + "\n" + LEVEL
        self.assertEqual(context.resolve(repo, program).receipt(), lookup(TABLE).receipt())
        peer, _ = fixture({"b.py": TABLE + LEVEL + "\n", "a.py": second + "\n"})
        self.assertEqual(context.resolve(peer, program).prefix, "")
        self.assertEqual(
            context.resolve(repo, second + "\n" + LEVEL.replace("end:", "other:")).prefix, ""
        )
        self.assertEqual(lookup(TABLE + "TIERS = []").prefix, "")

    def test_correct_trace_offsets_without_mutating_the_receipt(self):
        data = lookup(TABLE)
        shift = data.prefix.count("\n")
        self.assertGreater(shift, 0)
        before = [
            dict(
                value=["error", "KeyError"],
                events=[[shift + 4, "exception", "KeyError"]],
                frames=[[shift + 4, {"value": "str"}]],
            )
        ]
        with patch.object(execution_context, "spectrum", return_value=before) as trace:
            moved = data.trace(LEVEL, "return level(*x)", [[7]])
            self.assertEqual(moved[0]["events"], [[4, "exception", "KeyError"]])
            self.assertEqual(moved[0]["frames"], [[4, {"value": "str"}]])
            self.assertEqual(before[0]["events"][0][0], 4 + shift)
            self.assertEqual(trace.call_args.args[0], data.prefix + LEVEL)
            self.assertIsNone(data.trace("x=1", "return None", [[]]))
            before[0]["events"][0][0] = 1
            self.assertIsNone(data.trace(LEVEL, "return level(*x)", [[7]]))
        with patch.object(execution_context, "spectrum", return_value=None):
            self.assertIsNone(data.trace(LEVEL, "return level(*x)", [[7]]))

    def test_reuse_the_same_constants_for_parent_and_edited_function(self):
        data = lookup(TABLE)
        driver = "return level(*x)"
        samples = [[10], [9]]
        updated = LEVEL.replace(" <= ", " < ")
        self.assertEqual(data.receipt()["lines"], [1, 2, 3])
        if EXECUTE:
            before = execution_context.spectrum(LEVEL, driver, samples)
            self.assertEqual(before[0]["value"], ["error", "NameError"])
            after = data.trace(LEVEL, driver, samples)
            self.assertEqual([v["value"] for v in after], [["value", "a"], ["value", "a"]])
            self.assertEqual(after[0]["events"][0][0], 2)
            fixed = data.trace(updated, driver, samples)
            self.assertEqual([v["value"] for v in fixed], [["value", "b"], ["value", "a"]])

    def test_inverse_dictionary_and_exception_site(self):
        data = lookup(
            'DIRECT = {"north": 1,"south": 2}\nINVERSE = {v: k for k, v in DIRECT.items()}', ORIENT
        )
        self.assertEqual(data.receipt()["lines"], [1, 2])
        if EXECUTE:
            rows = data.trace(ORIENT, "return orient(*x)", [[2], [9]])
            self.assertEqual(
                [v["value"] for v in rows], [["value", "south"], ["error", "KeyError"]]
            )
            self.assertEqual(rows[1]["frames"][-1][0], 2)


if __name__ == "__main__":
    if EXECUTE:
        sys.argv.remove("--execute")
    unittest.main()
