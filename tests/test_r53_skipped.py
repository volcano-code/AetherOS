"""A swallowed iterator failure may bypass a check, without losing its lexical proof."""

import unittest

from aetheros.workbench import (
    atomic_edit,
    causal_fragments as fragments,
    causal_boundaries as proof,
)
from aetheros.workbench.causal_evidence import Profile
from aetheros.workbench.edit_policy import EditError
from test_r53_evidence import events
from test_r5_edit import fixture


FUNCTION = """def read(it, n, strict):
    with suppress(StopIteration):
        items = []
        for i in range(n):
            items.append(next(it))
        if strict and len(items) < n:
            raise ValueError('short')
    return items"""
IMPORT = "from contextlib import suppress\n"
GUARD = "if strict and len(items) < n: raise ValueError('short')"


class Skipped(unittest.TestCase):
    def data(self, src=FUNCTION, pre=IMPORT):
        repo, refs = fixture({"read.py": pre + src + "\n"})
        sites = {"A": refs["read"]}
        return repo, sites, atomic_edit.sources(repo, sites)

    def check(self, source=FUNCTION, pre=IMPORT, guard=GUARD):
        return proof.build(*self.data(source, pre), dict(at="A:8", python=guard, op="before"))

    def test_new_guard_uses_only_an_existing_check_and_proven_names(self):
        sol = self.check()
        self.assertIn("postcondition", sol["repairs"])
        self.assertEqual(sol["code"]["A"].count("raise ValueError"), 2)
        self.assertEqual(sol["code"]["A"].count("items = []"), 1)
        self.assertIn("with suppress(StopIteration):", sol["code"]["A"])
        self.assertEqual(
            proof.render(*self.data()[:2], sol["edits"]), (sol["code"], sol["modules"], sol["diff"])
        )

    def test_never_relax_checks_for_unknown_context_or_unbound_data(self):
        for source in [
            FUNCTION.replace("items = []", "items = next(it)"),
            FUNCTION.replace("items = []", "if strict: items = []"),
            FUNCTION.replace("append(next(it))", "append(unknown)"),
            FUNCTION.replace("append(next(it))", "append(next(it)); del items"),
            FUNCTION.replace("it, n, strict", "it, n, strict, suppress"),
            FUNCTION.replace("it, n, strict", "it, n, strict, len"),
            FUNCTION.replace("suppress(StopIteration)", "suppress(Exception)"),
            FUNCTION.replace("suppress(StopIteration)", "wrap(StopIteration)"),
        ]:
            with self.subTest(source=source), self.assertRaises(EditError):
                self.check(source)
        for pre in ("", IMPORT + "suppress = custom\n", "from other import suppress\n"):
            with self.assertRaises(EditError):
                self.check(pre=pre)
        for alt in (
            GUARD.replace("<", "<="),
            GUARD.replace("short", "bad"),
            GUARD.replace("items", "other"),
        ):
            with self.assertRaises(EditError):
                self.check(guard=alt)

    def test_require_an_observed_skip_and_a_stable_visit(self):
        repo, sites, sources = self.data()

        def options(bad, stable):
            rows = [bad, stable]
            p = Profile(sources, rows, [["error", "ValueError"], stable["value"]], "too little")
            return [
                a
                for a in fragments.catalog(repo, sites, sources, p, observations=rows)
                if a.kind == "postcondition"
            ]

        fail = events(2, 3, 4, 5, (5, "StopIteration"), 2, 8)
        good = events(2, 3, 4, 5, 4, 6, 2, 8)
        (sol,) = options(fail, good)
        self.assertEqual(sol.at, "A:8")
        self.assertFalse(options(fail, events(2, 3, 4, 5, 2, 8)))
        self.assertFalse(options(events(2, 3, 4, 5, 2, 8), good))
        self.assertFalse(options(events(2, 3, 4, 5, (5, "StopIteration"), 6, 2, 8), good))
        self.assertFalse(options(events(2, 3, 4, 5, (5, "OtherError"), 2, 8), good))
