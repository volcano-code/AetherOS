"""Partition and independent behavioral checks for the older supplemental cohort."""
import ast
from decimal import Decimal
from math import ceil
import unittest
from unittest.mock import patch

from aetheros.history import holdout, holdout_v3, holdout_v4, reserve_cases
from aetheros.history import ten_claw, ten_older, ten_recent
from aetheros.history.path_older import cohort
from aetheros.history.pilot import TASKS
from aetheros.history.ten_support import MINIMUM, PYTEST_IMAGE, canonical_json, runner


class SupplementalOlderTests(unittest.TestCase):
    def test_new_revisions_modules_and_localization_boundaries(self):
        previous = (*holdout.cohort(), *holdout_v3.cohort(), *holdout_v4.cohort(),
                    *reserve_cases.cohort(), *ten_recent.cohort(), *ten_older.cohort(),
                    *ten_claw.cohort())
        revisions = {rev.commit for case in previous for rev in (case.parent, case.fixed)}
        revisions.update(task.parent for task in TASKS)
        paths = {path for case in previous for path in (case.path, *case.others)}
        paths.update(path for task in TASKS for path in task.paths)
        self.assertEqual([case.key for case in cohort()], ["U05", "U06", "U07"])
        for case in cohort():
            case.check_split()
            self.assertNotIn(case.path, paths)
            self.assertEqual(len({case.path, *case.others}), 5)
            paths.add(case.path)
            self.assertNotIn(case.path, case.issue)
            self.assertNotIn(case.symbol.split(".")[-1], case.issue)
            for rev in (case.parent, case.fixed):
                self.assertNotIn(rev.commit, case.issue)
                self.assertNotIn(rev.commit, revisions)
                revisions.add(rev.commit)

    def test_rounding_by_timestep_and_terminal_zero(self):
        schedule, _, _ = cohort()
        same_value_different_steps = False
        for suite in MINIMUM:
            controls = problems = 0
            for (values, steps, a, b), expected in schedule.examples[suite]:
                indices = []
                for numerator in range(steps, 0, -1):
                    u = Decimal(numerator) / steps
                    if a == 2:
                        u = u.sqrt()
                    elif b == 2:
                        u = 1 - (1-u).sqrt()
                    idx = round(u*(len(values)-1))
                    if idx not in indices:
                        indices.append(idx)
                levels = [float(values[i]) for i in indices]
                same_value_different_steps |= len(set(levels)) != len(levels)
                self.assertEqual([*levels, 0.0], expected)
                if len(indices) == steps:
                    controls += 1
                else:
                    problems += 1
            self.assertTrue(controls and problems)
        self.assertTrue(same_value_different_steps)

    def test_independent_input_and_model_configuration(self):
        _, model, _ = cohort()
        for suite in MINIMUM:
            controls = changed = 0
            for data, output in model.examples[suite]:
                given, defaults, first, sampling, second, sampling2 = output
                self.assertEqual(given, data.get("config", {}))
                self.assertEqual(defaults, data.get("defaults", {}))
                self.assertEqual(sampling2, defaults)
                self.assertEqual(sampling, defaults | data.get("change", {}))
                self.assertEqual(second, given | data.get("extra", {}))
                self.assertEqual(first, second | data.get("override", {}))
                if given == first and sampling == defaults:
                    controls += 1
                else:
                    changed += 1
            self.assertTrue(controls and changed)

    def test_attention_grid_area_and_scale_with_nonsquare_cases(self):
        _, _, grid = cohort()
        for suite in MINIMUM:
            controls = problems = 0
            for (_, h, w, area), expected in grid.examples[suite]:
                self.assertEqual(expected[0] * expected[1], area)
                # Find the smallest dyadic stride whose square covers this area.
                stride = 1
                while stride*stride*area < h*w:
                    stride *= 2
                self.assertEqual(expected, [ceil(h/stride), ceil(w/stride)])
                raw = ceil((h*w/area)**0.5)
                if ceil(h/raw)*ceil(w/raw) == area:
                    controls += 1
                else:
                    problems += 1
            self.assertTrue(controls and problems)

    def test_driver_preserves_original_module_and_only_sends_requested_inputs(self):
        source = b"raise AssertionError('must run in the isolated image')\n"
        for case in cohort():
            seen = set()
            for suite, examples in case.examples.items():
                inputs, answers = zip(*examples, strict=True)
                simulated = [canonical_json(item) for item in answers]
                with patch.object(runner, "execute", return_value=(simulated, {})) as execute:
                    receipt = case.run(source, suite)
                self.assertEqual(receipt["matched"], len(examples))
                self.assertEqual("examples" in receipt, suite == "public")
                image, files, target = execute.call_args.args
                self.assertEqual((image, target, files[target]), (PYTEST_IMAGE, case.target, source))
                driver = files["independent.py"]
                self.assertNotIn(b"expected", driver)
                self.assertEqual(ast.literal_eval(ast.parse(driver).body[0].value), inputs)
                seen.add(receipt["collection_sha256"])
            self.assertEqual(len(seen), 3)
