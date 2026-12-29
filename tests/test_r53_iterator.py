"""Bounded generator samples and a narrowly witnessed two-guard continuation."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock
import warnings

from aetheros.workbench import causal_iterator as it
from scripts import aetheros_causal_propose as app
from test_r5_edit import fixture

SOURCE = """def ticks(limit, step):
    if limit is not 'forever' and limit < 0:
        raise ValueError('negative')
    n = 0
    while limit is 'forever' or n < limit:
        yield n
        n += 1
"""
ISSUE = {
    "issue": "Generate a bounded prefix of repeating ticks or stop at a finite limit.",
    "examples": [
        dict(args=["forever", 1], take=3, actual_error="TypeError", expected=[0, 1, 2]),
        dict(args=[2, 1], take=4, actual=[0, 1], expected=[0, 1]),
    ],
}


class IteratorEvidence(TestCase):
    def test_actual_wrong_result_before_prefix_normalization_and_success_after(self):
        from scripts import aetheros_causal_iterator as audit

        record = audit.replay(None)
        self.assertEqual((record["public_total"], record["public_repaired"]), (4, 3))
        self.assertEqual((record["held_total"], record["held_passed"]), (7, 7))
        self.assertEqual([r["failed"] for r in record["suite"].values()], [[], [], []])

    def test_reference_commit_key_cannot_substitute_for_source_content(self):
        from scripts import aetheros_causal_iterator as audit

        _, record, _, ctrl = audit.inputs()
        data = audit.panel.read(audit.TARGET)
        data["runs"]["reference"]["source"] = data["plan"]["reference"]
        with self.assertRaises(ValueError):
            audit.summarize(record, ctrl, data)


class Generator(TestCase):
    def setUp(self):
        self.enterContext(warnings.catch_warnings())
        warnings.simplefilter("ignore", SyntaxWarning)
        self.ticket = app.parse(ISSUE)
        self.repo, refs = fixture({"clock.py": SOURCE})
        self.hit = dict(sites=dict(A=refs["ticks"]))
        self.old = self.values(2)
        self.new = self.values(5)
        self.hit["observations"] = self.old
        self.justified = self.make_first()

    def values(self, line):
        converted = [[line, "exception", "TypeError"], [line, "return", ""]]
        return [
            dict(
                events=[[2, "line", ""]]
                + ([[4, "line", ""], [5, "line", ""]] if line == 5 else [])
                + converted,
                frames=[[line, {"limit": "str", "step": "int"}]],
                value=["error", "TypeError"],
            ),
            dict(
                events=[[i, "line", ""] for i in (2, 4, 5, 6, 7, 5, 6, 7, 5)] + [[5, "return", ""]],
                value=["value", [0, 1]],
            ),
        ]

    def make_first(self):
        import asyncio
        from aetheros.workbench import causal_search

        rows, _ = asyncio.run(
            causal_search.solve(
                self.repo,
                self.ticket,
                self.hit,
                None,
                trace=Mock(return_value=self.new),
                mode="rules",
            )
        )
        return rows[0]

    def test_prefix_is_bounded_for_each_example(self):
        self.assertEqual(self.ticket.inputs, [["forever", 1, 3], [2, 1, 4]])
        self.assertEqual(
            self.ticket.driver(self.hit["sites"]["A"]), it.PREFIX.replace("ENTRY", "ticks")
        )
        for size in [0, True, -1, 17, 1.5, "3", 2]:
            rows = deepcopy(ISSUE)
            rows["examples"][0]["take"] = size
            with self.assertRaises(ValueError):
                app.parse(rows)
        bad = deepcopy(ISSUE)
        del bad["examples"][1]["take"]
        with self.assertRaises(ValueError):
            app.parse(bad)

    def test_source_literal_interning_does_not_mask_a_runtime_string(self):
        from textwrap import indent
        from sys import intern

        word = intern("generated_mode")
        namespace = {"call": lambda x: [x is word, x == word]}
        exec("def observe(x):\n" + indent(it.PREFIX.replace("ENTRY", "call"), "    "), namespace)
        self.assertEqual(namespace["observe"]([word, 2]), [False, True])

    def test_only_the_two_operators_change(self):
        pair = it.pair(self.repo, self.ticket, self.hit, self.justified)
        self.assertEqual(
            pair["code"]["A"], SOURCE.rstrip().replace("is not", "!=").replace("is '", "== '")
        )
        self.assertEqual(pair["modules"]["clock.py"], (pair["code"]["A"] + "\n").encode())
        self.assertEqual(pair["anchors"], ["A:2", "A:5"])
        self.assertEqual(len([s for s in pair["diff"].splitlines() if s.startswith("+ ")]), 2)

    def test_no_forged_movement_or_reuse_of_an_unrelated_edit(self):
        for mutate in (
            lambda r: r.update(patch="0" * 64),
            lambda r: r.update(origin="written"),
            lambda r: r["movement"].update(to="A:4"),
            lambda r: r["observed"][0]["frames"][0][1].update(limit="int"),
            lambda r: r["feedback"].update(regressed=[1]),
        ):
            copy = deepcopy(self.justified)
            mutate(copy)
            with self.assertRaises(ValueError):
                it.pair(self.repo, self.ticket, self.hit, copy)

    def test_reject_if_no_finite_control_or_unsafe_loop(self):
        bad = deepcopy(self.ticket)
        bad.inputs[1][-1] = 2
        with self.assertRaises(ValueError):
            it.pair(self.repo, bad, self.hit, self.justified)
        for before, after in [
            ("is 'forever'", "is 'infinite'"),
            ("yield n", "emit(n)"),
            ("yield n", "yield next(stream)"),
            ("n += 1", "n += 1\n        limit = 1"),
            ("n += 1", "n += 1\n        while True: pass"),
            ("n < limit", "ready()"),
            ("n = 0", "limit = 'anything'"),
            ("n = 0", "if n: do_something()"),
            ("n += 1", "n -= 1"),
            ("n += 1", "global step"),
            ("n < limit", "n < threshold"),
            ("n += 1", "n = 0"),
        ]:
            text = SOURCE.replace(before, after)
            with self.subTest(after=after), self.assertRaises(ValueError):
                it.guards(it.atomic.function(text), 2, 5)

    def test_no_slot_for_an_inconclusive_or_passing_attempt(self):
        runner = Mock()
        for status in ("public_pass", "inconclusive"):
            result = it.recover(
                self.repo, self.ticket, self.hit, [self.justified, dict(status=status)], runner
            )
            self.assertEqual(result, (None, None))
        runner.assert_not_called()
        step, candidate = it.recover(
            self.repo, self.ticket, self.hit, [self.justified], Mock(return_value=None)
        )
        self.assertIsNone(candidate)
        self.assertFalse(step["executed"])
        self.assertEqual(step["status"], "inconclusive")

    def test_only_return_a_verified_pair_and_never_replay_a_patch_twice(self):
        fixed = deepcopy(self.new)
        fixed[0]["value"] = ["value", [0, 1, 2]]
        for obs in fixed:
            obs["events"] = [[i, "line", ""] for i in (2, 4, 5, 6, 7, 5, 6)]
            obs.pop("frames", None)
        trace = Mock(return_value=fixed)
        step, solution = it.recover(self.repo, self.ticket, self.hit, [self.justified], trace)
        self.assertEqual(step["status"], "public_pass")
        self.assertEqual(step["origin"], "rule")
        self.assertEqual(step["continued"], self.justified["patch"])
        self.assertEqual(step["patch"], app.fingerprint(solution["diff"]))
        self.assertEqual(step["feedback"]["repaired"], [0])
        self.assertEqual(
            it.recover(
                self.repo,
                self.ticket,
                self.hit,
                [self.justified, dict(step, status="failed")],
                trace,
            ),
            (None, None),
        )
        self.assertEqual(trace.call_count, 1)

    def test_extra_public_execution_must_preserve_the_stable_control(self):
        fail = deepcopy(self.new)
        fail[0]["value"] = ["value", [0, 1, 2]]
        fail[1]["value"] = ["value", [0, 1, 2, 3]]
        trace = Mock(return_value=fail)
        step, p = it.recover(self.repo, self.ticket, self.hit, [self.justified], trace)
        self.assertIsNone(p)
        self.assertEqual(step["error"], "regression")
        self.assertEqual(trace.call_count, 1)
        trace.reset_mock()
        self.assertEqual(it.recover(self.repo, self.ticket, self.hit, [], trace), (None, None))
        trace.assert_not_called()
