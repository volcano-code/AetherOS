"""Correct one comparison inside a table loop without trusting a runtime sample."""

from unittest import TestCase

from aetheros.workbench import causal_boundaries as limits, atomic_edit, causal_edit
from aetheros.workbench.edit_policy import EditError
from test_r53_context import LEVEL, TABLE
from test_r5_edit import fixture


class LoopProof(TestCase):
    def setUp(self):
        self.change = dict(at="A:3", python="if value < end:")

    def prepare(self, code=LEVEL, declarations=TABLE):
        repo, refs = fixture({"units.py": declarations + "\n" + code + "\n"})
        sites = {"A": refs["level"]}
        return repo, sites, atomic_edit.sources(repo, sites)

    def test_tighten_one_comparison_when_every_normal_exit_binds_nested_targets(self):
        args = self.prepare()
        with self.assertRaisesRegex(EditError, "unbound_local"):
            causal_edit.build(*args, self.change)
        candidate = limits.build(*args, self.change)
        self.assertEqual(candidate["code"]["A"], LEVEL.replace(" <= ", " < "))
        self.assertIn("nonempty_for", candidate["repairs"])
        self.assertEqual(
            candidate["modules"]["units.py"],
            (TABLE + "\n" + candidate["code"]["A"] + "\n").encode(),
        )
        self.assertEqual(
            limits.render(*args[:2], candidate["edits"]),
            (candidate["code"], candidate["modules"], candidate["diff"]),
        )

    def test_empty_unknown_mutable_and_singleton_zipped_with_tail_rejected(self):
        for declarations in [
            "",
            "TIERS = []",
            "TIERS = compute()",
            "TIERS = [a for a in data if keep(a)]",
            TABLE + "TIERS.clear()\n",
            TABLE.replace('("a", "b", "c")', '("a",)'),
            TABLE.replace("BOUNDS[1:]", "BOUNDS[3:]"),
            TABLE.replace("BOUNDS[1:]", "BOUNDS[:0]"),
            TABLE.replace("BOUNDS[1:]", "BOUNDS[-10:]"),
            TABLE + "TIERS = []\n",
            TABLE.replace("list(zip(BOUNDS, BOUNDS[1:]))", "zip(BOUNDS, BOUNDS[1:])"),
        ]:
            with self.subTest(text=declarations[:70]), self.assertRaises(EditError):
                limits.build(*self.prepare(declarations=declarations), self.change)

    def test_local_binding_deletion_and_unrelated_missing_names_still_fail(self):
        for code in [
            LEVEL.replace("level(value)", "level(value, TIERS)"),
            LEVEL.replace("return tag", "del tag\n    return tag"),
            LEVEL.replace("return tag", "return (tag, unknown)"),
            LEVEL.replace("return tag", "if value: orphan = 1\n    return orphan"),
            LEVEL.replace("return tag", "return tag if value else missing"),
        ]:
            with self.subTest(source=code), self.assertRaises(EditError):
                limits.build(*self.prepare(code), self.change)

    def test_do_not_relax_effect_control_or_body_checks(self):
        for change in [
            "if value < side_effect():",
            "if value < unknown:",
            "if value < n:",
            "if True:",
            "if value > end:",
            "if value < end:\n    return 'different'",
        ]:
            with self.subTest(change=change), self.assertRaises(EditError):
                limits.build(*self.prepare(), dict(self.change, python=change))

    def test_normal_edits_still_use_the_same_validator(self):
        args = self.prepare(
            "def level(value, end):\n    if value <= end:\n        return 0\n    return 1"
        )
        change = dict(self.change, at="A:2")
        self.assertEqual(limits.build(*args, change), causal_edit.build(*args, change))
