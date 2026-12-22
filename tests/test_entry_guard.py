"""A development probe may only add one bound literal early return."""

from unittest import TestCase

from aetheros.history import entry_guard as guard
from aetheros.history.snapshot import digest

MODULE = b'''def price(values):
    """Mean price."""
    return sum(values) / len(values)
'''
CITE = dict(path="src/price.py", symbol="price", revision="a"*40, function_start=1,
            start=3, end=3, sha256=digest(MODULE.splitlines()[2]))


class Guards(TestCase):
    def test_canonical_insertion_after_docstring(self):
        expected = MODULE.replace(b"    return", b"    if not values:\n        return 0\n    return")
        result, patch = guard.render(MODULE, CITE, "if not values: return 0")
        self.assertEqual(result, expected)
        self.assertIn(b"+    if not values:", patch)
        self.assertNotIn(b"-    return sum(values)", patch)
        self.assertIn(b"if len(values) == 0", guard.render(
            MODULE, CITE, "if len(values) == 0: return None")[0])

    def test_no_expansion_of_guard_scope(self):
        for text in ["if missing: return 0", "return 0", "if not values: return values[0]",
                     "if not values: return sum(values)", "if len(values) == 0: pass",
                     "if not values: return True\nelse: return False",
                     "if not values: return 0\nprint('x')", "if True: return -5",
                     "if values.clear(): return 0", "if not values: return 0; return 1"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                guard.render(MODULE, CITE, text)

    def test_unreadable_entry_and_stale_digest(self):
        with self.assertRaises(ValueError):
            guard.render(MODULE, dict(CITE, start=1, end=1, sha256=digest(MODULE.splitlines()[0])),
                         "if not values: return 0")
        with self.assertRaises(ValueError):
            guard.render(MODULE, dict(CITE, sha256="1"*64), "if not values: return 0")
