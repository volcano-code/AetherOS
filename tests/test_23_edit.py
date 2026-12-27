"""Native contracts use parent-relative, complete statements and a limited predicate edit."""

import unittest
from copy import deepcopy

from aetheros.workbench.local_repository import functions, Repository

SOURCE = """def lookup(path, name):
    key = name
    with open(path) as stream:
        values = read(stream)
    value = values.get(key)
    if value:
        publish(value)
    else:
        fail()
"""


def fixture(source=SOURCE):
    rev = "a" * 40
    code = source.encode()
    index = list(functions("service.py", code, rev))
    repo = Repository("services", rev, {"service.py": code}, index, [])
    return repo, index[0][0]


def change(at, new, op="replace"):
    return dict(at=str(at), op=op, new=new)


class BodyEdit(unittest.TestCase):
    def setUp(self):
        from aetheros.workbench import delivery_edit

        self.edit = delivery_edit.render
        self.repo, self.site = fixture()

    def test_none_check_does_not_move_or_duplicate_effectful_setup(self):
        code, modules, diff = self.edit(self.repo, self.site, [change(6, "if value is not None:")])
        self.assertEqual(
            modules["service.py"].decode(), SOURCE.replace("if value:", "if value is not None:")
        )
        self.assertEqual(code["A"] + "\n", modules["service.py"].decode())
        self.assertIn("+    if value is not None:", diff)
        self.assertIn("--- a/service.py", diff)

    def test_guard_prepends_without_replacing_any_sibling(self):
        repo, site = fixture(
            "def first(items):\n    if len(items) == 1:\n        return items[0]\n    return items[-1]\n"
        )
        _, modules, _ = self.edit(repo, site, [change(2, 'if not items:\n    return ""', "before")])
        self.assertEqual(
            modules["service.py"].decode().splitlines()[1:3],
            ["    if not items:", '        return ""'],
        )
        self.assertTrue(modules["service.py"].endswith(repo.files["service.py"].split(b"\n", 1)[1]))

    def test_narrow_fallback_refuses_new_reads_and_moved_effects(self):
        for raw in (
            [change(6, "if other is not None:")],
            [change(6, "if value() is not None:")],
            [change(6, "if value is not None:"), change(7, "publish(key)")],
            [change(6, "if value is not None:"), change(4, "values = leak(stream)")],
            [change(6, "if value is not None:"), change(6, "return False")],
            [change(6, "if value is not None:\n    send(value)")],
            [change(6, "if value is not None: # hidden\n    return", "before")],
            [change(1, "return None")],
            [change(6, "if value is not None:", "guess")],
            [dict(change(6, "if value is not None:"), path="tests/test_app.py")],
            [change(6, "if value:")],
            [],
        ):
            with self.subTest(raw=raw), self.assertRaises((SyntaxError, ValueError)):
                self.edit(self.repo, self.site, raw)

    def test_ignore_fake_coordinates_even_for_equal_code(self):
        for bad in (
            dict(self.site, symbol="bogus"),
            dict(self.site, end=7),
            dict(self.site, revision="f" * 40),
        ):
            with self.assertRaises(ValueError):
                self.edit(self.repo, deepcopy(bad), [change(6, "if value is not None:")])
