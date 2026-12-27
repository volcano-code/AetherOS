"""A model chooses the actual edit in each form. The host restricts its syntax."""

import ast
from types import SimpleNamespace
from unittest import TestCase

from aetheros.history.ten_model import validate
from aetheros.workbench import recovery_prompt as prompts


class Forms(TestCase):
    def test_public_partial_match_allows_exactly_one_count_revision(self):
        from aetheros.workbench import recovery_ops as ops

        text = r"re.fullmatch(r'[0-9]{2}[a-z]{1}', val)"
        history = dict(repaired=[0], regressed=[], edits=[dict(at="A1", new=text)], cases=[])
        spec = ops.form(
            history, ["A1"], SimpleNamespace(role="return"), prompts.single_pattern(history, ["A1"])
        )
        reply = dict(target="count_2", width="at_least")
        validate(spec["schema"], reply)
        new = prompts.translate(spec, reply, ["A1"], history)[0]["new"]
        self.assertIn("[0-9]{2}[a-z]{1,}", new)
        with self.assertRaises(ValueError):
            prompts.translate(spec, dict(reply, target="count_3"), ["A1"], history)

    def test_static_repeat_follows_paired_producers_with_same_operation_only(self):
        from test_twenty_edit import fixture, select
        from aetheros.workbench import expression_edit

        template = "def repair(z):\n    a = z[0].reshape(1)\n    b = z[1].%s(1)\n    c = a + b\n    return c\n"
        for operation, expected in (("reshape", ["a", "b"]), ("copy", [])):
            repo, sites = fixture(template % operation)
            table = expression_edit.catalog(repo, sites)
            anchor = select(table, "value", "a + b")
            keys = prompts.paired_sources(table, [dict(anchors=[anchor], error="unchanged")])
            self.assertEqual([table[k].note for k in keys], expected)
            self.assertFalse(
                prompts.paired_sources(table, [dict(anchors=[anchor], error="invalid_reply")])
            )

    def test_mapping_form_has_real_key_and_input_alternatives(self):
        from aetheros.workbench import recovery_ops as ops

        slot = SimpleNamespace(
            role="element",
            node=ast.parse("enc.translate(item + 'string')", mode="eval").body,
            ctx=SimpleNamespace(
                keys=dict(K0="left", K1="right"), fields=["enc.codes", "enc.labels"]
            ),
        )
        history = dict(
            repaired=[],
            regressed=[],
            edits=[dict(at="A1", new="enc.translate(K1)")],
            cases=[dict(exception="ValueError")],
        )
        spec = ops.form(history, ["A1"], slot, None)
        props = spec["schema"]["properties"]
        self.assertEqual(len(props["prefix"]["enum"]), 4)
        self.assertIn("enc.translate(item)", props["items"]["enum"])
        self.assertNotIn("OLD", props["items"]["enum"])
        self.assertNotIn("enc.translate(item + 'string')", props["items"]["enum"])

    def test_split_a_pure_chain_without_erasing_guards_or_duplicating_effects(self):
        from aetheros.workbench import recovery_ops as ops

        for text in ("x is not None and 1 <= x < 6", "x is not None and (x >= 1 and x < 6)"):
            parts = ops.bounds(text)
            self.assertTrue(parts)
            self.assertEqual(
                ops.reduce_bounds(text, dict(lower="remove", upper="keep")),
                "x is not None and x < 6",
            )
            self.assertNotIn("6", ops.reduce_bounds(text, dict(lower="keep", upper="remove")))
            with self.assertRaises(ValueError):
                ops.reduce_bounds(text, dict(lower="remove", upper="remove"))
        for text in (
            "start < fn() <= end",
            "1 < x < 3 or end",
            "1 <= x and y < 3",
            "3 < x < 4 < 5",
            "x is None",
            "1 < x + 1 < 7",
        ):
            self.assertIsNone(ops.bounds(text), text)

    def test_quantifier_edit_preserves_every_other_character_and_rejects_extra_keys(self):
        from aetheros.workbench import recovery_ops as ops

        pattern = r"^([A-Z]{3}\.[0-9]{2})$"
        self.assertEqual(ops.counts(pattern), ["[A-Z]{3}", "[0-9]{2}"])
        new = ops.quantify(pattern, dict(count_1="exactly", count_2="at_least"))
        self.assertEqual(new, r"^([A-Z]{3}\.[0-9]{2,})$")
        for edit in (
            dict(count_1="exactly"),
            dict(count_1="0", count_2="exactly"),
            dict(count_1="exactly", count_2="exactly", count_3="bad"),
        ):
            with self.assertRaises(ValueError):
                ops.quantify(pattern, edit)
        for text in (r"\[a-z]{2}", r"[a-z]{5000}", r"(?=.{10})", r"[0-9]{2,}"):
            self.assertEqual(ops.counts(text), [])

    def test_dispatch_only_at_same_anchor_and_never_splice_more_syntax(self):
        from aetheros.workbench import recovery_ops as ops

        text = "x is not None and 1 <= x < 9"
        history = dict(repaired=[], regressed=[], edits=[dict(at="A1", new=text)], cases=[])
        slot = SimpleNamespace(role="condition")
        self.assertIsNone(ops.form(history, ["A2"], slot, None))
        spec = ops.form(history, ["A1"], slot, None)
        ok = dict(lower="keep", upper="remove")
        validate(spec["schema"], ok)
        with self.assertRaises(ValueError):
            validate(spec["schema"], dict(ok, upper="drop"))
        self.assertEqual(
            prompts.translate(spec, ok, ["A1"], history),
            [dict(at="A1", new="x is not None and 1 <= x")],
        )
        expr = ops.join(dict(prefix="m[A]", items="f(x)", suffix="m[B]"))
        self.assertEqual(ast.unparse(ast.parse(expr, mode="eval")), "[m[A]] + f(x) + [m[B]]")
        with self.assertRaises((ValueError, SyntaxError)):
            ops.join(dict(prefix="x] + [f()", items="a", suffix="x"))

    def test_length_constraints_are_all_supplied_by_the_model(self):
        from aetheros.workbench import recovery_ops as ops

        new = ops.check_value(
            dict(
                accept="isinstance(OLD, str) and OLD",
                valid="OLD",
                overflow="len(OLD)>4",
                shorten="OLD[:3]+'!'",
                fallback="'?'",
            )
        )
        self.assertEqual(
            new, "(OLD[:3] + '!' if len(OLD) > 4 else OLD) if isinstance(OLD, str) and OLD else '?'"
        )
