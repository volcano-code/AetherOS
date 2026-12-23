"""Verify the independence of the older R4-11 cases and their behavioral oracles."""
import ast
import re
import unittest
from unittest.mock import patch

from aetheros.history import holdout, holdout_v3, holdout_v4, reserve_cases
from aetheros.history import path_claw, path_older, path_recent, ten_claw, ten_older, ten_recent
from aetheros.history.eleven_older import cohort
from aetheros.history.pilot import TASKS
from aetheros.history.ten_support import MINIMUM, PYTEST_IMAGE, canonical_json, runner


class OlderHistoryTests(unittest.TestCase):
    def test_fresh_revisions_targets_and_disjoint_inputs(self):
        earlier = [case for group in (holdout, holdout_v3, holdout_v4, reserve_cases, ten_recent,
                                      ten_older, ten_claw, path_recent, path_older, path_claw)
                   for case in group.cohort()]
        commits = {rev.commit for case in earlier for rev in (case.parent, case.fixed)}
        commits.update(t.parent for t in TASKS)
        paths = {case.path for case in earlier} | {t.target for t in TASKS}
        self.assertEqual([c.key for c in cohort()], ["V05", "V06", "V07"])
        for case in cohort():
            self.assertNotIn(case.path, paths)
            paths.add(case.path)
            self.assertEqual(len({case.path, *case.others}), 5)
            for rev in (case.parent, case.fixed):
                self.assertNotIn(rev.commit, commits)
                self.assertNotIn(rev.commit, case.issue)
                commits.add(rev.commit)
            self.assertNotIn(case.path, case.issue)
            self.assertNotIn(case.symbol.split(".")[-1], case.issue)
            case.check_split()
            self.assertEqual(len(case.examples["public"]), 3)

    def test_merge_keeps_markers_and_only_flattens_flagged_columns_once(self):
        case, _, _ = cohort()
        for suite in MINIMUM:
            affected = set()
            for (flags, rows), expected in case.examples[suite]:
                expanded = flags or [False] * len(rows[0])
                columns = list(zip(*rows, strict=True))
                affected.add(any(on and any(isinstance(v, dict) for v in entries)
                                 for on, entries in zip(expanded, columns, strict=True)))
                for on, entries, output in zip(expanded, columns, expected, strict=True):
                    values = [v for item in entries
                              for v in (item if on and isinstance(item, list) else [item])]
                    self.assertEqual(canonical_json(values), canonical_json(output))
            self.assertEqual(affected, {True, False})

    def test_selector_grammar_and_lossless_version_strings(self):
        _, case, _ = cohort()
        invalid, suffix_chars = 0, set()
        for suite in MINIMUM:
            affected = set()
            for selector, expected in case.examples[suite]:
                owner, rest = selector.split("@")[0].split("/")
                tag = selector.split("@")[1]
                components = tag.removeprefix("v").split(".", 2)
                valid = owner[0].isalnum() and rest and len(owner) <= 39
                if tag != "latest":
                    valid = (valid and len(components) == 3 and all(c.isdigit() for c in components[:2])
                             and components[-1][0].isdigit() and tag.isascii()
                             and all(c.isalnum() or c in "-_." for c in tag))
                self.assertEqual([owner, rest, tag] if valid else None, expected)
                if not valid:
                    invalid += 1
                suffix = re.sub(r"^v?\d+[.]\d+[.]\d+", "", tag) if valid and tag != "latest" else ""
                affected.add(bool(suffix))
                suffix_chars.update(suffix)
            self.assertEqual(affected, {True, False})
        self.assertGreaterEqual(invalid, 3)
        self.assertTrue(set("-_.") <= suffix_chars)

    def test_clone_precedence_including_false_values(self):
        _, _, case = cohort()
        for suite in MINIMUM:
            affected = set()
            for data, result in case.examples[suite]:
                original = data["original"]
                live = data.get("sibling", original)
                wanted = data.get("override", original)
                affected.add("override" not in data and original != live)
                self.assertEqual(canonical_json([wanted, live, live]), canonical_json(result))
            self.assertEqual(affected, {True, False})

    def test_driver_imports_whole_module_and_withholds_expected_values(self):
        source = b"raise AssertionError('only the container may run this')\n"
        for case in cohort():
            digests = set()
            for suite, examples in case.examples.items():
                inputs, outputs = zip(*examples, strict=True)
                fake = [canonical_json(v) for v in outputs]
                with patch.object(runner, "execute", return_value=(fake, {})) as execute:
                    result = case.run(source, suite)
                image, files, target = execute.call_args.args
                self.assertEqual((image, target, files[target]), (PYTEST_IMAGE, case.target, source))
                driver = files["independent.py"]
                self.assertNotIn(b"expected", driver)
                self.assertNotIn(b"/tmp/", driver)
                tree = ast.parse(driver)
                self.assertEqual(ast.literal_eval(tree.body[0].value), inputs)
                imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
                self.assertIn(case.path.removesuffix(".py").replace("/", "."), imports)
                self.assertEqual(result["matched"], result["total"])
                self.assertEqual("examples" in result, suite == "public")
                digests.add(result["collection_sha256"])
            self.assertEqual(len(digests), 3)
