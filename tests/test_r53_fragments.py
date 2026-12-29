"""Generate a bound expression and retain precise authorship for semantic alternatives."""

from unittest import TestCase

from aetheros.workbench import causal_fragments as f, atomic_edit, causal_evidence
from aetheros.workbench.edit_policy import EditError
from test_r5_edit import fixture
from test_r53_context import TABLE, LEVEL


class Fragments(TestCase):
    def setup_problem(self, text, lines, declarations=""):
        self.repo, refs = fixture({"main.py": declarations + text + "\n"})
        (site,) = refs.values()
        self.sites = {"A": site}
        self.sources = atomic_edit.sources(self.repo, self.sites)
        observed = [dict(events=[[n, "line", ""] for n in lines], value=["value", 0])]
        self.info = causal_evidence.Profile(
            self.sources, observed, [["value", 1]], "incorrect result"
        )

    def apply(self, at, python):
        return f.compile_change(self.repo, self.sites, self.sources, self.info, at, python)

    def catalog(self):
        return f.catalog(self.repo, self.sites, self.sources, self.info)

    def test_value_edit_keeps_the_assignment_and_utf8_comment(self):
        self.setup_problem("def calc(n):\n    总计 = n - 3  # preserve\n    return 总计", [2, 3])
        goal = "    总计 = n + 3  # preserve"
        self.assertIn(goal, self.apply("A:2", "n + 3")["code"]["A"])
        self.assertIn(goal, self.apply("A:2", "总计 = n + 3")["code"]["A"])
        with self.assertRaises(EditError):
            self.apply("A:2", "wrong = n + 3")

    def test_multiline_condition_keeps_both_branches(self):
        initial = "def decide(n):\n    if (n\n            > 2):  # note\n        return 1\n    else:\n        return 0"
        self.setup_problem(initial, [2, 3, 6])
        for value in ["n >= 2", "if n >= 2:"]:
            self.assertIn("if (n >= 2):  # note", self.apply("A:2", value)["code"]["A"])
        with self.assertRaises(EditError):
            self.apply("A:4", "2")

    def test_reject_unrelated_or_incomplete_code(self):
        self.setup_problem("def inc(n):\n    return n - 1", [2])
        for code in [
            "n - 1",
            "n + ",
            "return n+1; use()",
            "n + 1 # ignored",
            "n + 1\nraise KeyError",
            "unknown + 2",
            "A:2 | n+1",
            "",
        ]:
            with self.subTest(code=code), self.assertRaises(EditError):
                self.apply("A:2", code)
        self.assertIn("return n + 1", self.apply("A:2", "return n + 1")["code"]["A"])

    def test_guard_is_a_single_precondition_not_a_new_suite(self):
        self.setup_problem(
            "def trim(seq):\n    if len(seq) > 2:\n        return seq[1:]\n    return seq[0]",
            [2, 4],
        )
        ok = self.apply("A:2", "if not seq: return seq")
        self.assertEqual(ok["edits"][0]["op"], "before")
        for bad in ["if True: return seq", "if not seq: seq = []", "if not seq: return seq; f()"]:
            with self.assertRaises(EditError):
                self.apply("A:2", bad)

    def test_comparison_alternatives_do_not_touch_sentinels(self):
        self.setup_problem(
            "def is_empty(s):\n    if s is not '':\n        return 1\n    return 0", [2, 3]
        )
        items = self.catalog()
        fixed = next(r for r in items if r.kind == "value_comparison")
        self.assertIn("!=", fixed.python)
        self.setup_problem(
            "def call(v):\n    if v is None:\n        return 1\n    return 0", [2, 4]
        )
        self.assertFalse(any(r.kind == "value_comparison" for r in self.catalog()))

    def test_boolean_parts_and_bounded_lookup(self):
        self.setup_problem(
            "def ready(x, y):\n    if x or y:\n        return 1\n    return 0", [2, 3]
        )
        parts = [x for x in self.catalog() if x.kind == "restrict_branch"]
        self.assertEqual({a.python for a in parts}, {"if x:", "if y:"})
        self.setup_problem(LEVEL, [2, 3, 4, 5], TABLE)
        self.assertTrue(any("nonempty_for" in x.proposal["repairs"] for x in self.catalog()))

    def test_single_pass_input_is_cached_only_outside_repeated_inner_consumers(self):
        source = (
            "def pairs(xs, ys):\n    for x in xs:\n        for y in ys:\n            yield x, y"
        )

        def snapshots():
            return [
                c
                for c in f.catalog(
                    self.repo,
                    self.sites,
                    self.sources,
                    self.info,
                    issue="generator unexpectedly exhausted",
                )
                if c.kind == "snapshot"
            ]

        self.setup_problem(source, [2, 3, 4, 3, 2, 3, 2])
        (item,) = snapshots()
        self.assertEqual((item.at, item.python), ("A:2", "ys = tuple(ys)"))
        self.assertIn("ys = tuple(ys)\n    for x", item.proposal["code"]["A"])
        self.assertFalse(any(c.kind == "snapshot" for c in self.catalog()))
        self.setup_problem(source, [2, 3, 4])
        self.assertFalse(snapshots())
        self.setup_problem(source.replace("for x in", "for ys in"), [2, 3, 4, 3, 2, 3, 2])
        self.assertFalse(snapshots())
        self.setup_problem(source.replace("yield x, y", "ys.clear()"), [2, 3, 4, 3, 2, 3, 2])
        self.assertFalse(snapshots())

    def test_an_optional_callback_cannot_be_silently_skipped_along_a_new_branch(self):
        self.setup_problem(
            "def sort(values, project=None, strict=True):\n"
            "    items = values if project is None else map(project, values)\n"
            "    return tuple(items)",
            [2, 3],
        )
        for expression in (
            "values if project is None else map(project, values) if not strict else values",
            "values if strict or project is None else map(project, values)",
            "values",
            "values if project is None else (strict and map(project, values))",
        ):
            with self.subTest(text=expression), self.assertRaisesRegex(EditError, "lost_callback"):
                self.apply("A:2", expression)
        self.assertTrue(
            self.apply("A:2", "map(project, values) if project is not None else values")
        )
        self.assertTrue(
            self.apply("A:2", "tuple(map(project, values)) if project is not None else values")
        )
        self.assertTrue(self.apply("A:3", "list(items)"))

    def test_callback_restriction_does_not_classify_unrelated_calls_as_optional(self):
        self.setup_problem(
            "def choose(x, transform):\n    return transform(x) if x is not None else None", [2]
        )
        self.assertTrue(self.apply("A:2", "x"))

    def test_cannot_copy_or_claim_an_offered_alternative(self):
        self.setup_problem("def off(n):\n    return n - 1", [2])
        draft = self.apply("A:2", "n + 1")
        option = next(a for a in self.catalog() if "n + 1" in a.python)
        self.assertEqual(f.identity(draft), option.syntax)
        self.assertLessEqual(len({c.syntax for c in self.catalog()}), f.LIMIT)
