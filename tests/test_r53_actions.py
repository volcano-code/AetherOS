"""Source-derived interventions for a failed model edit. No reference fixes."""

from unittest import TestCase
import ast

from aetheros.workbench import causal_actions as actions, causal_edit
from aetheros.workbench.causal_evidence import Profile
from test_r5_edit import fixture


def menu(text, path, *, name="f", error=None):
    repo, refs = fixture({"service.py": text + "\n"})
    sites = {"A": refs[name]}
    sources = {"A": text}
    events = [[n, "line", ""] for n in path]
    if error:
        events.append([path[-1], "exception", error])
    obs = dict(value=["error", error] if error else ["value", False], events=events)
    p = Profile(sources, [obs], [["value", "never put this string into a patch"]], "")
    return repo, sites, actions.catalog(repo, sites, sources, p)


class Actions(TestCase):
    def candidates(self, source, path, **options):
        repo, sites, ideas = menu(source, path, **options)
        self.assertEqual(len(set(x.syntax for x in ideas)), len(ideas))
        self.assertLessEqual(len(ideas), actions.LIMIT)
        for item in ideas:
            changed = item.proposal
            self.assertEqual(
                causal_edit.render(repo, sites, changed["edits"]),
                (changed["code"], changed["modules"], changed["diff"]),
            )
            self.assertNotIn("never put", changed["diff"])
            ast.parse(changed["code"]["A"])
        return {i.kind: i.python for i in reversed(ideas)}

    def test_negated_ordering_changes_only_the_last_comparison(self):
        source = (
            "def f(x, bound):\n    while x and not x[-1] > bound:\n        x.pop()\n    return x"
        )
        choices = self.candidates(source, [2, 3, 2, 4])
        self.assertEqual(choices["boundary"], "while x and x[-1] < bound:")

    def test_no_duplicate_variants_for_an_inverted_boundary(self):
        _, _, choices = menu(
            "def f(x,y):\n    if not x > y:\n        return x\n    return y", [2, 3]
        )
        self.assertEqual([q.python for q in choices if q.kind == "boundary"], ["if x < y:"])

    def test_negative_count_can_short_circuit_a_slice_consumption(self):
        code = "def f(xs, limit,islice):\n    return len(list(islice(xs, limit + 1))) == limit"
        _, _, choices = menu(code, [2], error="ValueError")
        self.assertTrue(any(q.kind == "count" and "limit >= 0 and " in q.python for q in choices))
        self.assertNotIn(
            "count", self.candidates("def f(xs,n):\n    return len(xs)==n", [2], error="ValueError")
        )

    def test_spacing_reuses_an_existing_separator_on_a_differing_literal(self):
        code = "def f(x):\n    yield f'| {x}'"
        repo, refs = fixture({"service.py": code + "\n"})
        sites, sources = {"A": refs["f"]}, {"A": code}
        steps = [dict(value=["value", "a| b"], events=[[2, "line", ""]])]
        pr = Profile(sources, steps, [["value", "a | b"]], "")
        self.assertTrue(
            any(
                q.kind == "spacing" and " | " in q.python
                for q in actions.catalog(repo, sites, sources, pr)
            )
        )
        self.assertNotIn("spacing", self.candidates(code, [2]))

    def test_preserve_default_factory_and_avoid_double_evaluation(self):
        source = "def f(seq=None):\n    rows = seq or list()\n    return rows"
        self.assertIn("seq is not None", self.candidates(source, [2, 3])["default"])
        self.assertNotIn("default", self.candidates("def f(read):\n    return read() or 1", [2]))

    def test_only_forward_an_existing_named_argument(self):
        code = "def g(*, active=False):\n    return active\n\ndef f(*, active=False):\n    if active:\n        return g()\n    return g(active=active)"
        repo, refs = fixture({"service.py": code + "\n"})
        site = {"A": refs["f"]}
        source = code[code.index("def f(") :]
        p = Profile(
            {"A": source},
            [dict(value=["value", False], events=[[2, "line", ""], [3, "line", ""]])],
            [["value", True]],
            "",
        )
        choices = actions.catalog(repo, site, {"A": source}, p)
        self.assertIn("return g(active=active)", [x.python for x in choices if x.kind == "forward"])
        self.assertNotIn("forward", self.candidates("def f(x,unused):\n    return len(x)", [2]))

    def test_handler_inside_a_loop_can_stop_after_callback(self):
        code = "def f(seq,missing):\n    for i in range(3):\n        try:\n            yield next(seq)\n        except StopIteration:\n            missing()"
        choices = self.candidates(code, [2, 3, 4, 5, 6, 2, 3, 4, 5, 6, 2])
        self.assertEqual(choices["terminate"], "return")
        self.assertNotIn("terminate", self.candidates("def f(x):\n    x()\n    return 0", [2, 3]))

    def test_denom_guard_uses_original_comparison_and_return(self):
        source = (
            "def f(x,y):\n    ratio=x/(2*y)\n    if ratio < 0:\n        return -1\n    return 2"
        )
        text = self.candidates(source, [2], error="ZeroDivisionError")["zero"]
        self.assertIn("2 * y == 0", text)
        self.assertIn("return -1", text)

    def test_change_one_operator_at_a_time_even_with_shared_ast_singletons(self):
        _, _, ideas = menu("def f(x,y,z):\n    return x + y + z", [2])
        self.assertEqual({q.python for q in ideas}, {"return x - y + z", "return x + y - z"})

    def test_mapping_probe_preserves_body(self):
        choices = self.candidates(
            "def f(m,k):\n    if m[k]:\n        return m[k]\n    return 0", [2, 4]
        )
        self.assertEqual(choices["lookup"], "if m.get(k):")

    def test_slice_membership_requires_a_full_prefix(self):
        code = "def f(x,keys):\n    if x[:3] in keys:\n        return True\n    return False"
        self.assertEqual(
            self.candidates(code, [2, 3])["prefix"], "if len(x) >= 3 and x[:3] in keys:"
        )

    def test_assertion_failure_can_reuse_an_existing_input_error(self):
        code = "def f(x):\n    if x is None:\n        raise TypeError()\n    assert isinstance(x, int)\n    return x"
        self.assertIn(
            "raise TypeError", self.candidates(code, [2, 4], error="AssertionError")["validation"]
        )
        self.assertNotIn("validation", self.candidates(code, [2, 4, 5]))

    def test_report_the_current_item_instead_of_the_collection(self):
        code = "def f(items):\n    for label in items:\n        if not label:\n            raise ValueError(f'{items!r} missing')"
        self.assertIn("{label!r}", self.candidates(code, [2, 3, 4])["item"])

    def test_no_progress_on_repeated_read_can_exit_after_probe(self):
        code = "def f(stream):\n    line = ''\n    while not line:\n        line = stream.read(2)\n    return"
        choices = self.candidates(code, [2, 3, 4, 3, 4], error="TimeoutError")
        self.assertEqual(choices["eof"], "if not line: return")
        self.assertNotIn("eof", self.candidates(code, [2, 3, 4, 3, 5]))

    def test_no_candidates_outside_observed_code(self):
        self.assertEqual(self.candidates("def f(x):\n    return x\n    return x+1", [2]), {})
