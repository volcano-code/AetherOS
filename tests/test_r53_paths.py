"""Control-flow checks with real, bounded traces from isolated Python.

Run this file with --execute to obtain all observations again in the pinned
test image. The fixtures contain events only. No archived Python is executed.
"""

from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.causal_walkthrough import CASES, PATH  # noqa: E402
from aetheros.workbench import execution_context  # noqa: E402
from aetheros.workbench.causal_evidence import Profile  # noqa: E402

EXECUTE = __name__ == "__main__" and "--execute" in sys.argv


def observe(name):
    sources, driver, inputs, _ = CASES[name]
    program = "\n".join(sources.values())
    if name == "helper":
        program += "\ntransform=helper"
    return execution_context.spectrum(program, driver, inputs)


class ObservedPaths(unittest.TestCase):
    def profile(self, name):
        sources, _, _, expected = CASES[name]
        fixture = json.loads(PATH.read_bytes())[name]
        self.assertEqual(fixture["case"], fingerprint(CASES[name]))
        if EXECUTE:
            self.assertEqual(fingerprint(observe(name)), fingerprint(fixture["observations"]))
        profile = Profile(
            sources,
            fixture["observations"],
            [["value", v] for v in expected],
            name,
            aliases={"B": "transform"},
        )
        self.assertEqual(profile.failed, [0])
        return profile

    def test_break_skips_else_while_continue_reaches_the_loop(self):
        p = self.profile("loop")
        self.assertEqual(p.edges["A:7"]["break"], {0})
        self.assertEqual(p.edges["A:5"]["continue"], {1})
        self.assertEqual(p.edges["A:3"]["exhausted"], {1})
        self.assertIn("A:8", p.dependencies["A:11"])
        self.assertNotIn("A:10", p.dependencies["A:11"])

    def test_handled_error_and_uncaught_exception_in_finally(self):
        p = self.profile("exception")
        self.assertEqual(p.origins, {"A:9": {0}})
        self.assertEqual(p.exceptions["A:3"], {"KeyError"})
        self.assertEqual(p.edges["A:3"]["error"], {0})
        self.assertEqual(p.dependencies["A:9"], {"A:5"})

    def test_guarded_sequence_match_records_both_edges(self):
        p = self.profile("match")
        self.assertEqual(p.edges["A:3"]["match"], {0, 3})
        self.assertEqual(p.edges["A:3"]["miss"], {1, 2})
        self.assertEqual(p.dependencies["A:4"], {"A:3"})

    def test_call_alias_and_falsey_default(self):
        p = self.profile("helper")
        self.assertEqual(p.callees["A:2"], {"B:2"})
        self.assertIn("default_none", p.signals["B:2"])
        self.assertIn("falsey_fallback", p.signals["B:2"])
        self.assertEqual(p.relationship("A:2", "B:2"), "callee")

    def test_yielding_an_empty_item_does_not_mean_no_output(self):
        p = self.profile("generator")
        self.assertEqual(p.surplus, {"A:6"})
        self.assertNotIn("A:5", p.ranked)

    def test_recursive_call_omits_a_defaulted_parameter(self):
        p = self.profile("recursion")
        self.assertEqual(p.omitted["A:4"], ["keep"])
        self.assertIn("A:4", p.repeated)


if __name__ == "__main__":
    if EXECUTE:
        sys.argv.remove("--execute")
    unittest.main()
