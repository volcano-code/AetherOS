"""Immutable parent coordinates, coordinated hunks and static validation."""

from copy import deepcopy
from hashlib import sha256
from unittest import TestCase

from test_21_vectors import snapshot
from aetheros.workbench import atomic_edit as editor

FILES = {
    "orders.py": """from items import adjust

def total(x):
    # Keep this comment
    old = x - 1
    y = (
        old + 1
    )
    return adjust(y)

def stamp(x):
    return x
""",
    "items.py": """class Item:
    @staticmethod
    def offset(x):
        "Existing documentation"
        return x - 1

def adjust(y):
    return y - 1
""",
}


def edit(at, new="", op="replace"):
    return dict(at=at, op=op, new=new)


def fixture(files=FILES):
    repo = snapshot(files)
    refs = {c["symbol"]: c for c, *_ in repo.index}
    return repo, refs


class AtomicEdits(TestCase):
    def setUp(self):
        self.repo, self.refs = fixture()
        self.sites = {"A": self.refs["total"], "B": self.refs["adjust"]}
        self.original = deepcopy(self.repo.files)

    def render(self, changes):
        return editor.render(self.repo, self.sites, changes)

    def test_atomic_rewrite_insert_delete_and_multiline_replace(self):
        changes = [
            edit("A:3", op="delete"),
            edit("A:4", "y = x"),
            edit("A:7", "if y < 0:\n    return 0", "before"),
            edit("B", "def adjust(y):\n    return y + 1", "rewrite"),
        ]
        code, modules, patch = self.render(changes)
        self.assertEqual(self.render(list(reversed(changes))), (code, modules, patch))
        self.assertEqual(self.repo.files, self.original)
        self.assertNotIn("old", code["A"])
        self.assertIn("    if y < 0:\n        return 0", code["A"])
        self.assertIn(b"    # Keep this comment", modules["orders.py"])
        self.assertEqual(set(modules), set(FILES))
        self.assertEqual(patch.count("--- a/"), 2)
        self.assertEqual(editor.from_diff(self.repo, self.sites, patch), (code, modules, patch))

    def test_same_module_offsets_class_indent_decorators_and_last_line(self):
        self.sites["A"] = self.refs["Item.offset"]
        changes = [
            edit(
                "A",
                'def offset(x):\n    "Existing documentation"\n    if not x:\n        return 0\n    return x + 1',
                "rewrite",
            ),
            edit("B:2", "return y * 2"),
        ]
        code, modules, patch = self.render(changes)
        self.assertEqual(list(modules), ["items.py"])
        self.assertIn(b"@staticmethod\n    def offset(x):", modules["items.py"])
        self.assertIn(b"\n            return 0", modules["items.py"])
        self.assertTrue(modules["items.py"].endswith(b"    return y * 2\n"))
        self.assertEqual(editor.from_diff(self.repo, self.sites, patch), (code, modules, patch))

    def test_insert_after_and_header_preserve_block(self):
        repo, refs = fixture({"z.py": "def price(x):\n    if x:\n        return 0\n    return 1\n"})
        code, _, _ = editor.render(
            repo,
            {"A": refs["price"]},
            [edit("A:2", "if x is None:", "header"), edit("A:3", "x += 1", "after")],
        )
        self.assertIn("if x is None:\n        return 0\n        x += 1", code["A"])

    def test_conflicts_stale_references_and_layered_diagnostics_are_atomic(self):
        for layer, changes in [
            ("scope", [edit("A:5", "return 1")]),
            ("scope", [edit("A:4", "y = x"), edit("A:4", "y = x+2")]),
            (
                "scope",
                [edit("B", "def adjust(y):\n    return y", "rewrite"), edit("B:2", "return 5")],
            ),
            ("syntax", [edit("A:7", "return (")]),
            ("scope", [edit("B", "def other(y):\n    return y", "rewrite")]),
            ("scope", [edit("B", "def adjust(x):\n    return x", "rewrite")]),
            ("scope", [edit("B", "def adjust(y):\n    return y\n\nx=10", "rewrite")]),
            ("policy", [edit("B:2", "import os\nreturn y")]),
            ("policy", [edit("B:2", "return open('new')")]),
            ("policy", [edit("B:2", "return missing_value")]),
            ("policy", [edit("B:2", "return y.__class__")]),
            ("policy", [edit("B:2", "return y - 1")]),
        ]:
            with (
                self.subTest(layer=layer, changes=changes),
                self.assertRaises(editor.EditError) as error,
            ):
                self.render(changes)
            self.assertEqual(error.exception.layer, layer)
            self.assertEqual(self.repo.files, self.original)
        self.sites["B"] = dict(self.sites["B"], sha256=sha256(b"other").hexdigest())
        with self.assertRaises(editor.EditError):
            self.render([edit("A:7", "return adjust(x)")])

    def test_reject_overlaps_and_changes_to_protected_effects(self):
        repo, refs = fixture({"log.py": "def log(x):\n    if x:\n        print(x)\n    return x\n"})
        for changes in [
            [edit("A:2", "return 0"), edit("A:3", "return x")],
            [edit("A:3", "print(x + 1)")],
            [edit("A:2", op="delete")],
            [edit("A:4", "print(x)\nreturn x")],
        ]:
            with self.assertRaises(editor.EditError):
                editor.render(repo, {"A": refs["log"]}, changes)

    def test_patch_path_range_context_and_scope_are_not_trusted(self):
        _, _, patch = self.render([edit("B:2", "return y * 2")])
        for bad in [
            patch + patch,
            patch.replace("items.py", "../items.py"),
            patch.replace("def adjust", "def bad"),
            patch.replace("+    return y * 2", "+    return y * 2\n+import math"),
            patch.replace("+    return y * 2", "+    return open('x')"),
            "--- a/orders.py\n+++ b/orders.py\n@@ -11 +11 @@\n-    return x\n+    return 7\n",
        ]:
            with self.subTest(patch=bad), self.assertRaises(editor.EditError):
                editor.from_diff(self.repo, self.sites, bad)
        self.assertEqual(self.repo.files, self.original)

    def test_allow_only_local_list_operations_and_read_only_helper(self):
        text = """class Cost:
    def formatted(self):
        return '{}'.format(self.value)

    def change(self):
        return self.value

def clean(xs):
    working = []
    working.sort(key=lambda x: x)
    return working
"""
        repo, refs = fixture({"p.py": text})
        editor.render(repo, {"A": refs["Cost.change"]}, [edit("A:2", "return self.formatted()")])
        editor.render(
            repo,
            {"A": refs["clean"]},
            [
                edit("A:3", "working.sort(key=lambda x: -x)"),
                edit("A:4", "working[1:] = reversed(working[1:])", "before"),
            ],
        )
        for code in [
            "xs[1:] = reversed(xs[1:])",
            "xs.sort()",
            "working = xs\nworking[1:] = xs",
            "working.sort(key=lambda x: print(x))",
        ]:
            with self.assertRaises(editor.EditError):
                editor.render(repo, {"A": refs["clean"]}, [edit("A:4", code, "before")])
        with self.assertRaises(editor.EditError):
            editor.render(repo, {"A": refs["Cost.change"]}, [edit("A:2", "return self.other()")])

    def test_module_constants_in_top_level_branches(self):
        src = "if True:\n    FLAG = True\nelse:\n    FLAG = False\n\ndef double(x):\n    return x\n"
        repo, refs = fixture({"app.py": src})
        editor.render(repo, {"A": refs["double"]}, [edit("A:2", "return x * 2 if FLAG else x")])

    def test_nested_helper_can_change_branches_but_not_capture_new_effects(self):
        text = "def total(a, b):\n    def choose(x):\n        return a and x or b\n    return choose(0)\n"
        repo, refs = fixture({"choices.py": text})

        def change(expr):
            new = text.replace("return a and x or b", expr)
            return editor.render(repo, {"A": refs["total"]}, [edit("A", new, "rewrite")])

        change("if a:\n            return x\n        return b")
        with self.assertRaises(editor.EditError):
            change("return print(a)")
        with self.assertRaises(editor.EditError):
            change("return unknown_value")
