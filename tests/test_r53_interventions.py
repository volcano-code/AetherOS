"""Changing a branch for diagnosis is not authorization to submit that mutation."""

from unittest import TestCase

from aetheros.workbench import autopilot, causal_interventions as probe
from test_r53_evidence import events
from test_r5_edit import fixture


def scenario(src, issue, inputs, observations, goals):
    repo, refs = fixture({"values.py": src + "\n"})
    ticket = autopilot.Ticket(issue, inputs, goals, [r["value"] for r in observations])
    return repo, ticket, dict(sites={"A": refs["f"]}, observations=observations)


def mode(src=None):
    return scenario(
        src
        or "LEGACY = False\ndef f(name):\n    if LEGACY:\n        return\n    return name.startswith('ab')",
        "Detect prefixes on both old and new systems.",
        [["ab"], ["cd"], ["abc"]],
        [events(2, 3, outcome=None), events(2, 3, outcome=None), events(2, 4, outcome=True)],
        [["value", True], ["value", False], ["value", True]],
    )


def convert(issue="Use an implicit zero for missing digits."):
    return scenario(
        "def f(code, digits):\n    if code and digits:\n        return code, int(digits)",
        issue,
        [["red", None], ["blue", None], ["red", "33"]],
        [events(2, outcome=None), events(2, outcome=None), events(2, 3, outcome=["red", 33])],
        [["value", ["red", 0]], ["value", ["blue", 0]], ["value", ["red", 33]]],
    )


def moved():
    return [
        events(2, 3, (3, "TypeError"), exc="TypeError"),
        events(2, 3, (3, "TypeError"), exc="TypeError"),
        events(2, 3, outcome=["red", 33]),
    ]


def repaired():
    return [events(2, 4, outcome=x) for x in (True, False, True)]


class Diagnosis(TestCase):
    def run_case(self, case, *answers):
        self.probes = []
        responses = iter(answers)

        def trace(program, driver, inputs):
            self.assertEqual(inputs, case[1].inputs)
            self.probes.append(program)
            return next(responses)

        return probe.inspect(*case, trace)

    def test_diagnostic_constant_never_part_of_a_real_patch(self):
        facts, options = self.run_case(mode(), repaired())
        self.assertIn("and False", self.probes[0])
        self.assertEqual(facts[0]["repaired"], [0, 1])
        self.assertFalse(facts[0]["regressed"])
        self.assertEqual(options[0]["kind"], "premature_return")
        patch = options[0]["proposal"]["diff"]
        self.assertNotIn("and False", patch)
        self.assertIn("-    if LEGACY:", patch)
        self.assertNotIn("+    return True", patch)

    def test_mix_of_regression_and_no_change_does_not_authorize_removal(self):
        bad = repaired()
        bad[-1]["value"] = ["value", False]
        for result in (bad, mode()[2]["observations"]):
            facts, options = self.run_case(mode(), result)
            self.assertEqual(options, [])
            self.assertEqual(len(facts), 1)

    def test_reaching_a_new_conversion_without_a_default_explains_the_failure(self):
        facts, options = self.run_case(convert(), moved())
        self.assertEqual(facts[0]["new_error_at"], "A:3")
        self.assertIn("or True", self.probes[0])
        self.assertEqual(len(options), 1)
        self.assertEqual(options[0]["kind"], "numeric_default")
        patch = options[0]["proposal"]["diff"]
        self.assertIn("if code:", patch)
        self.assertIn("int(0 if digits is None else digits)", patch)
        self.assertEqual(len(options[0]["proposal"]["edits"]), 2)
        self.assertNotIn("or True", patch)
        self.assertNotIn("if code and digits:", options[0]["proposal"]["code"]["A"])

    def test_require_a_stated_default_and_consistent_exception_origin(self):
        wrong = moved()
        wrong[0] = events(2, (2, "TypeError"), exc="TypeError")
        mixed = moved()
        mixed[0] = events(2, 3, (3, "ValueError"), exc="ValueError")
        for case, reply in [
            (convert("Check this."), moved()),
            (convert(), wrong),
            (convert(), mixed),
        ]:
            with self.subTest(issue=case[1].issue):
                _, opts = self.run_case(case, reply)
                self.assertEqual(opts, [])

    def test_never_intervene_on_a_call_an_explicit_raise_or_loop(self):
        for src in [
            "def f(name):\n    if check(name):\n        return\n    return name",
            "def f(name):\n    if name:\n        raise ValueError\n    return name",
            "def f(name):\n    while name:\n        return\n    return name",
        ]:
            self.assertEqual(self.run_case(mode(src)), ([], []))
            self.assertFalse(self.probes)

    def test_inconclusive_or_missing_parent_cannot_seed_a_followup(self):
        for reply in (None, [], repaired()[:-1]):
            facts, options = self.run_case(mode(), reply)
            self.assertEqual(facts[0]["status"], "inconclusive")
            self.assertEqual(options, [])
        repo, ticket, hit = mode()
        ticket.actual[0] = ["value", 12]
        with self.assertRaises(ValueError):
            self.run_case((repo, ticket, hit))
        self.assertEqual(self.probes, [])

    def test_mixed_split_points_to_a_predicate_without_selecting_its_inverse(self):
        case = scenario(
            "def f(n):\n    if n < 5:\n        return 1\n    return 0",
            "Include the boundary.",
            [[5], [4], [6]],
            [events(2, 4), events(2, 3, outcome=1), events(2, 4)],
            [["value", 1], ["value", 1], ["value", 0]],
        )
        facts, options = self.run_case(
            case, [events(2, 3, outcome=1), events(2, 4), events(2, 3, outcome=1)]
        )
        self.assertIn("not n < 5", self.probes[0])
        self.assertIsNone(facts[0]["force"])
        self.assertEqual(facts[0]["repaired"], [0])
        self.assertEqual(facts[0]["regressed"], [1, 2])
        self.assertFalse(options)

    def test_need_opposite_baseline_and_no_external_write(self):
        case = mode()
        case[1].expected[2] = ["value", None]
        self.assertEqual(self.run_case(case), ([], []))
        case = mode(
            "LEGACY=True\ndef f(name):\n    if LEGACY:\n        return\n    store[0] = name\n    return name"
        )
        self.assertEqual(self.run_case(case), ([], []))
