"""Historic proposals are diagnostic only. Do not silently repair them during projection."""

from unittest import TestCase
from test_twenty_edit import fixture, LOOKUP

from aetheros.history import twenty_regression as audit


class Projection(TestCase):
    def test_same_dictionary_ast_can_be_expressed_without_unlocking_the_dictionary(self):
        repo, sites = fixture(LOOKUP)
        changed = LOOKUP.replace('judge.get("why", "default")', 'judge.get("why") or "default"')
        edits, changes, _, _ = audit.project(repo, sites, changed)
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0]["proof"]["role"], "dict_value")
        self.assertIn("keep this", changes["A"])

    def test_projection_cannot_repair_a_different_proposal_or_drop_effects(self):
        repo, sites = fixture(LOOKUP)
        for changed in (
            LOOKUP,
            LOOKUP.replace("text", "alt"),
            LOOKUP.replace("return {", "print(judge)\n    return {"),
            LOOKUP.replace('judge.get("why", "default")', 'open("absent")'),
            LOOKUP.replace('"a": 1', '"a": 1, "new": 2'),
        ):
            with self.assertRaises(ValueError):
                audit.project(repo, sites, changed)

    def test_projection_requires_unique_key_and_exact_unchanged_surroundings(self):
        duplicate = LOOKUP.replace('"b": 2', '"a": 2')
        repo, sites = fixture(duplicate)
        with self.assertRaises(ValueError):
            audit.project(repo, sites, duplicate.replace("default", "new"))
        repo, sites = fixture(LOOKUP)
        with self.assertRaises(ValueError):
            audit.project(
                repo,
                sites,
                LOOKUP.replace("default", "new").replace(
                    "def repair(judge)", "def repair(judge=None)"
                ),
            )

    def test_two_timestamps_may_be_wrapped_while_size_and_path_are_preserved(self):
        src = 'def repair(path):\n    return {"path": path, "size": size(path), "first": stat(path), "last": clock(path)}\n'
        repo, sites = fixture(src)
        changed = src.replace("stat(path)", "int(stat(path) * 1000)").replace(
            "clock(path)", "int(clock(path) * 1000)"
        )
        edits, changes, _, _ = audit.project(repo, sites, changed)
        self.assertEqual(len(edits), 2)
        self.assertEqual(changes["A"], changed.strip())
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            audit.project(repo, sites, changed.replace("size(path)", "0"))
