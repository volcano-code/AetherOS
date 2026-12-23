"""Synthetic, nonexecuting tests of the post-freeze editor."""

import json
import unittest

from aetheros.history import patch_refine, patch_v4
from aetheros.history.snapshot import digest


def edit(source, start, end, replacement, *, editor=patch_refine, op="edit", **cite_fields):
    cite = dict(path="src/effect.py", symbol="adjust", revision="a"*40, function_start=1,
                start=1, end=len(source.splitlines()), sha256=digest(source.rstrip().encode()))
    cite.update(cite_fields)
    return editor.render(source.encode(), cite, json.dumps(dict(
        action=op, start=str(start), end=str(end), replacement=replacement)))


NUMERIC = """def adjust(values, limit):
    result = ops.where(values < limit, 10, 0).float()
    return result
"""
MAPPING = """def adjust(word: str):
    token = keep(word)

    word = pattern.sub('?', word)
    return restore(word, token)
"""
MAPPED = """word = pattern.sub('?', word)
word = word.replace('&', 'and')
word = word.replace('!', 'bang')"""
BRANCH = """def adjust(title, tag):
    rows = ['header']
    rows.append('intro')
    if title:
        rows.append(f'title=[{title}],')
    if tag:
        rows.append(tag)
    return rows
"""
DEFAULT = """if title:
    rows.append(f'title=[{title}],')
else:
    rows.append(f'title=[unset],')"""
KEYWORD = """def adjust(model, batch, width, stride):
    return model.transform(batch, size=width).transpose(0, 1).float()
"""
EXTENDED = "return model.transform(batch, size=width, stride=stride).transpose(0, 1).float()"


CONDITIONAL = """def adjust(model, data, width, limit):
    if width:
        side = width // 2
        result = model.resize(data["value"], height=side).movedim(0, -1)
        record(result)
    else:
        result = data
    return result
"""
ENLARGED = 'result = model.resize(data["value"], height=side, width=side).movedim(0, -1)'


class RefineTests(unittest.TestCase):
    def test_preserves_frozen_editor(self):
        request = ("def adjust(n):\n    return n + 1\n", 2, 2, "return n - 1")
        self.assertEqual(edit(*request), edit(*request, editor=patch_v4))

    def test_literals_in_nested_call(self):
        line = "result = ops.where(values < limit, 0.5, -1).float()"
        actual, diff = edit(NUMERIC, 2, 2, line)
        self.assertEqual(actual.decode(), NUMERIC.replace("10, 0", "0.5, -1"))
        self.assertIn(b"--- a/src/effect.py", diff)
        for change in ("values > limit, 1, 0", "values < limit, read(), 0",
                       "values < limit, True, 0", "values < limit, 1e999, 0"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                edit(NUMERIC, 2, 2, "result = ops.where(" + change + ").float()")
        for before, after in (("ops", "other"), ("float()", "int()"), ("result", "self.out"),
                              ("where", "write"), ("0.5", "limit")):
            with self.subTest(after=after), self.assertRaises(ValueError):
                edit(NUMERIC, 2, 2, line.replace(before, after))

    def test_blank_anchor_and_contiguous_mappings(self):
        module, _ = edit(MAPPING, 3, 4, MAPPED)
        self.assertIn(b"    word = pattern.sub('?', word)\n    word = word.replace", module)
        self.assertTrue(module.endswith(b"    return restore(word, token)\n"))
        single, _ = edit(MAPPING, 5, 5, "word = word.replace('b', 'c')", op="insert")
        self.assertIn(b"    word = word.replace('b', 'c')", single)

    def test_rejects_non_literal_or_changed_data_flow(self):
        for bad in (MAPPED.replace("?", "#"), MAPPED.replace("'!'", "''"),
                    MAPPED.replace("'!'", "read()"), MAPPED.replace("'&'", "token"),
                    MAPPED.replace("'and'", "'"+("x"*65)+"'"),
                    MAPPED.replace("word.replace", "token.replace"),
                    MAPPED.replace("word.replace", "word.split"),
                    MAPPED + "\nword = word.replace('x', 'y')"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit(MAPPING, 3, 4, bad)
        with self.assertRaises(ValueError):
            edit(MAPPING.replace(": str", ""), 3, 4, MAPPED)
        with self.assertRaises(ValueError):
            edit(MAPPING, 3, 5, MAPPED)

    def test_only_preserves_an_adjacent_complete_if(self):
        expected = BRANCH.replace("    if tag:", "    else:\n        rows.append(f'title=[unset],')\n    if tag:")
        for last in (5, 6):
            with self.subTest(last=last):
                self.assertEqual(edit(BRANCH, 4, last, DEFAULT)[0].decode(), expected)
        with self.assertRaises(ValueError):
            edit(BRANCH, 4, 7, DEFAULT)

    def test_rejects_modified_test_receiver_default_and_binding(self):
        for bad in (DEFAULT.replace("if title", "if tag"), DEFAULT.replace("{title}", "{tag}"),
                    DEFAULT.replace("unset", "{title}"), DEFAULT.replace("unset", ""),
                    DEFAULT.replace("title=[unset]", "other=[unset]"),
                    DEFAULT.replace("rows.append(f'title=[unset]", "tag.append(f'title=[unset]"),
                    DEFAULT + "\n    run()"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit(BRANCH, 4, 6, bad)
        for source in (BRANCH.replace("['header']", "get_list()"),
                       BRANCH.replace("rows.append('intro')", "rows = tag")):
            with self.assertRaises(ValueError):
                edit(source, 4, 5, DEFAULT)

    def test_add_keyword_preserving_chain(self):
        actual, _ = edit(KEYWORD, 2, 2, EXTENDED)
        self.assertEqual(actual.decode(), KEYWORD.replace("size=width", "size=width, stride=stride"))
        for bad in (EXTENDED.replace("0, 1", "1, 0"), EXTENDED.replace("size=width", "size=stride"),
                    EXTENDED.replace("stride=stride", "out=stride"),
                    EXTENDED.replace("stride=stride", "stride=read()"),
                    EXTENDED.replace("stride=stride", "stride=unknown"),
                    EXTENDED.replace("stride=stride", "stride=width, steps=stride"),
                    EXTENDED.replace("transform", "write"), EXTENDED.replace("batch", "width")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit(KEYWORD, 2, 2, bad)
        with self.assertRaises(ValueError):
            edit(KEYWORD.replace("transform", "save"), 2, 2, EXTENDED.replace("transform", "save"))

    def test_shadowed_inputs_and_indirect_writes_are_blocked(self):
        reset = MAPPING.replace("token = keep(word)", "word = factory()")
        with self.assertRaises(ValueError):
            edit(reset, 3, 4, MAPPED)
        reassigned = KEYWORD.replace("    return", "    stride = factory()\n    return")
        with self.assertRaises(ValueError):
            edit(reassigned, 3, 3, EXTENDED)
        global_rows = BRANCH.replace("    rows =", "    global rows\n    rows =")
        with self.assertRaises(ValueError):
            edit(global_rows, 5, 7, DEFAULT)
        rebound = BRANCH.replace("if title:", "if (rows := other):")
        with self.assertRaises(ValueError):
            edit(rebound, 4, 6, DEFAULT.replace("if title:", "if (rows := other):"))

    def test_sibling_keyword_in_the_middle_and_fixed_positional_chain(self):
        original = "return model.resize(batch, width=width, height=width).movedim(-1, 0)"
        expanded = original.replace("height=width", "stride=stride, height=width")
        source = KEYWORD.splitlines()[0] + "\n    " + original + "\n"
        actual, _ = edit(source, 2, 2, expanded)
        self.assertEqual(actual.decode(), source.replace(original, expanded))
        for bad in (expanded.replace("height=width", "height=stride"),
                    expanded.replace("stride=stride", "**stride"),
                    expanded.replace("movedim", "transpose")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit(source, 2, 2, bad)

    def test_reuse_keyword_value_in_one_branch(self):
        module, _ = edit(CONDITIONAL, 4, 4, ENLARGED)
        expected = CONDITIONAL.replace("height=side", "height=side, width=side")
        self.assertEqual(module.decode(), expected)
        alternative = CONDITIONAL.replace("if width:", "if not width:\n        return data\n    else:")
        alternative = alternative.replace("    else:\n        result = data\n", "")
        module, _ = edit(alternative, 6, 6, ENLARGED)
        self.assertEqual(module.decode(), alternative.replace("height=side", "height=side, width=side"))

    def test_reject_branch_edits_to_other_statements(self):
        expanded = CONDITIONAL.replace("height=side", "height=side, width=side")
        for bad in (expanded.replace("if width:", "if limit:"),
                    expanded.replace("result = data", "result = limit"),
                    expanded.replace("record(result)", "record(limit)"),
                    expanded.replace("side = width", "side = limit"),
                    expanded.replace("return result", "return data"),
                    expanded.replace("    else:", "    elif data:")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit(CONDITIONAL, 2, 8, "\n".join(bad.splitlines()[1:]))

    def test_reject_unrelated_input_or_nested_branch(self):
        for bad in ("limit", "width", "other", "side + 1", "get_value()"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                edit(CONDITIONAL, 4, 4, ENLARGED.replace("width=side", "width=" + bad))
        nested = CONDITIONAL.replace("        result = model", "        if data:\n            result = model")
        with self.assertRaises(ValueError):
            edit(nested, 5, 5, ENLARGED)
        with self.assertRaises(ValueError):
            edit(CONDITIONAL.replace("side = width // 2", "pass"), 4, 4, ENLARGED)

    def test_reject_changed_citation_or_signature(self):
        with self.assertRaises(ValueError):
            edit(KEYWORD, 2, 2, EXTENDED, sha256="0"*64)
        with self.assertRaises(ValueError):
            edit(KEYWORD, 1, 2, EXTENDED)
