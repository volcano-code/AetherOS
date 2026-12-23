"""Older ComfyUI fixtures must remain fresh, disjoint, and behaviorally meaningful."""
import ast
from dataclasses import replace
import json
from pathlib import PurePosixPath
import unittest
from unittest.mock import patch

from aetheros.history import holdout, holdout_v3, holdout_v4, reserve_cases
from aetheros.history.pilot import TASKS
from aetheros.history.ten_older import cohort
from aetheros.history.ten_support import MINIMUM, PYTEST_IMAGE, canonical_json, runner


class OlderHistoryTests(unittest.TestCase):
    def test_pinned_distinct_defects_with_five_inputs(self):
        cases = cohort()
        previous = (*holdout.cohort(), *holdout_v3.cohort(), *holdout_v4.cohort(),
                    *reserve_cases.cohort())
        revisions = {rev.commit for case in previous for rev in (case.parent, case.fixed)}
        revisions.update(task.parent for task in TASKS)
        paths = {path for case in previous for path in (case.path, *case.others)}
        self.assertEqual([c.key for c in cases], ["T05", "T06", "T07"])
        for case in cases:
            with self.subTest(case=case.key):
                self.assertEqual(case.repository, holdout_v4.COMFY)
                self.assertEqual(len({case.path, *case.others}), 5)
                self.assertNotIn(case.path, paths)
                paths.add(case.path)
                self.assertNotIn(case.path, case.issue)
                self.assertNotIn(case.symbol.split(".")[-1], case.issue)
                for rev in (case.parent, case.fixed):
                    self.assertRegex(rev.commit, "^[0-9a-f]{40}$")
                    self.assertRegex(rev.tree, "^[0-9a-f]{40}$")
                    self.assertNotIn(rev.commit, revisions)
                    self.assertNotIn(rev.commit, case.issue)
                    revisions.add(rev.commit)

    def test_duplicate_inputs_rejected_across_suites(self):
        for case in cohort():
            case.check_split()
            rows = case.examples
            duplicate = [rows["regression"][0], *rows["independent"][1:]]
            with self.assertRaises(ValueError):
                replace(case, examples=dict(rows, independent=duplicate)).check_split()

    def test_every_suite_exercises_failures_and_controls(self):
        settings, paths, sigmas = cohort()
        for suite, minimum in MINIMUM.items():
            for case in (settings, paths, sigmas):
                self.assertGreaterEqual(len(case.examples[suite]), minimum)
            valid = invalid = 0
            for source, expected in settings.examples[suite]:
                if source is None:
                    self.assertEqual(expected, {})
                    continue
                try:
                    value = json.loads(source)
                except json.JSONDecodeError:
                    self.assertEqual(expected, {})
                    invalid += 1
                else:
                    self.assertEqual(expected, value)
                    valid += 1
            self.assertTrue(valid and invalid)
            resolved = untouched = 0
            for (_, groups), expected in paths.examples[suite]:
                for group in groups.values():
                    for kind, entries in (group or {}).items():
                        if kind in ("base_path", "is_default"):
                            continue
                        for path in entries.splitlines():
                            if not path:
                                continue
                            if PurePosixPath(path).is_absolute():
                                self.assertIn([kind, path, group.get("is_default", False)], expected)
                                untouched += 1
                            elif not group.get("base_path"):
                                resolved += 1
                self.assertTrue(all(PurePosixPath(item[1]).is_absolute() for item in expected))
            self.assertTrue(resolved and untouched)
            overlap = exhausted = 0
            for (levels, step), (left, right) in sigmas.examples[suite]:
                if step >= len(levels):
                    self.assertEqual([left, right], [levels, []])
                    exhausted += 1
                else:
                    self.assertEqual(left[-1], right[0])
                    self.assertEqual(len(left), step+1)
                    self.assertEqual(left + right[1:], levels)
                    overlap += 1
            self.assertTrue(overlap and exhausted)

    def test_isolated_inputs_and_host_only_scoring(self):
        module = b"raise AssertionError('never import on host')\n"
        for case in cohort():
            seen = set()
            for suite, examples in case.examples.items():
                inputs, answers = zip(*examples, strict=True)
                simulated = [canonical_json(item) for item in answers]
                simulated[0] = "error:ValueError"
                with patch.object(runner, "execute", return_value=(simulated, {})) as execute:
                    receipt = case.run(module, suite)
                self.assertEqual(receipt["matched"], len(examples)-1)
                self.assertEqual("examples" in receipt, suite == "public")
                image, files, target = execute.call_args.args
                self.assertEqual((image, target, files[target]), (PYTEST_IMAGE, case.target, module))
                code = files["independent.py"]
                self.assertNotIn(b"expected", code)
                self.assertEqual(ast.literal_eval(ast.parse(code).body[0].value), inputs)
                seen.add(receipt["collection_sha256"])
            self.assertEqual(len(seen), 3)
