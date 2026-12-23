"""Check history separation and fixture contracts without importing upstream code."""
import ast
from dataclasses import replace
import unittest
from unittest.mock import patch

from aetheros.history import (
    holdout, holdout_v3, holdout_v4, path_claw, path_older, path_recent, pilot, reserve_cases,
    ten_claw, ten_older, ten_recent, ten_support,
)
from aetheros.history.eleven_recent import cohort
from aetheros.ledger.models import canonical_json


class RecentDefects(unittest.TestCase):
    def test_fresh_commits_and_modules(self):
        earlier = (holdout, holdout_v3, holdout_v4, reserve_cases, ten_older, ten_recent, ten_claw,
                   path_older, path_recent, path_claw)
        used = [case for catalog in earlier for case in catalog.cohort()]
        commits = {r.commit for case in used for r in (case.parent, case.fixed)}
        commits.update(t.parent for t in pilot.TASKS)
        commits.update([pilot.jobs.FIX, pilot.human.FIX, "2b63add0ad975d5f2f0cdc3d4fd8e71ae6553cbf"])
        paths = {p for case in used for p in (case.path, *case.others)}
        paths.update(t.target.removeprefix("src/") for t in pilot.TASKS)
        current = cohort()
        self.assertEqual([case.key for case in current], ["V01", "V02", "V03", "V04"])
        self.assertEqual(len({case.pr for case in current}), 4)
        self.assertEqual(len({case.symbol for case in current}), 4)
        self.assertEqual(len({case.path for case in current}), 4)
        self.assertEqual(len({r.commit for case in current for r in (case.parent, case.fixed)}), 8)
        for case in current:
            self.assertEqual(case.repository, holdout_v4.COMFY)
            self.assertNotIn(case.path, paths)
            self.assertTrue({case.parent.commit, case.fixed.commit}.isdisjoint(commits))
            self.assertEqual(len({case.path, *case.others}), 5)
            for item in (case.path, case.fixed.commit, case.symbol.split(".")[-1]):
                self.assertNotIn(item, case.issue)

    def test_import_intact_target_and_disjoint_examples(self):
        for case in cohort():
            case.check_split()
            self.assertEqual(len(case.examples["public"]), 3)
            overlap = dict(case.examples, regression=[*case.examples["regression"], case.examples["public"][0]])
            with self.assertRaisesRegex(ValueError, "overlapping inputs"):
                replace(case, examples=overlap).check_split()
            tree = ast.parse(case.script)
            module = case.path.removesuffix(".py").replace("/", ".")
            self.assertIn(module, {n.module for n in tree.body if isinstance(n, ast.ImportFrom)})
            self.assertIn("call", {n.name for n in tree.body if isinstance(n, ast.FunctionDef)})
            names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
            self.assertTrue(names.isdisjoint({"eval", "exec", "compile", "random", "tempfile"}))
            for path, data in case.stubs.items():
                compile(data, path, "exec", dont_inherit=True)

    def test_examples_keep_types_and_unaffected_outputs(self):
        for case in cohort():
            for rows in case.examples.values():
                for x, y in rows:
                    self.assertLessEqual(len(canonical_json(y).encode()), 1024)
                    if case.key == "V01":
                        self.assertEqual(y["waits"], ["gpu"] if x["stream"] else [])
                        self.assertEqual(y["ready"], list(range(x["next"])))
                        self.assertEqual(y["unpinned"], [i for i, tag in enumerate(x["signatures"])
                                                         if tag is not None])
                        self.assertEqual(y["pending"], [])
                    elif case.key == "V02":
                        self.assertEqual(y[0], x["configured"] if x["configured"] is not None else x["dtype"])
                        self.assertEqual(y[2], x["options"])
                        options = x["options"].copy()
                        if x["metadata"] is not None:
                            options["quantization_metadata"] = x["metadata"]
                        self.assertEqual(y[1], options)
                    elif case.key == "V03":
                        self.assertEqual(y, sorted(y))
                        self.assertEqual(len({name for name, _ in y}), len(y))
                        self.assertTrue(all(isinstance(t, str) and not name.startswith("_") for name, t in y))
                    else:
                        self.assertIs(type(y), int)
                        size = x.get("cast", 4)
                        if x["elements"] is None:
                            self.assertEqual(y, 0)
                        else:
                            self.assertEqual(y, x["elements"] * 2 * (x["bytes"] if size is None else size))

    @patch.object(ten_support.runner, "execute")
    def test_expected_outputs_stay_on_host(self, execute):
        for case in cohort():
            execute.reset_mock()
            suites = ("public", "regression", "independent")
            module = b"raise AssertionError('test fixture must not be imported on host')\n"
            execute.side_effect = [([canonical_json(y) for _, y in case.examples[s]], {}) for s in suites]
            runs = [case.probe(module), *case.assess(module, None)]
            self.assertEqual(len({run["collection_sha256"] for run in runs}), 3)
            for suite, run, call in zip(suites, runs, execute.call_args_list, strict=True):
                image, files, target = call.args
                self.assertEqual(image, ten_support.PYTEST_IMAGE)
                self.assertEqual(files[target], module)
                source = files["independent.py"]
                compile(source, "independent.py", "exec", dont_inherit=True)
                items = ast.literal_eval(ast.parse(source).body[0].value)
                self.assertEqual(items, tuple(x for x, _ in case.examples[suite]))
                self.assertEqual(run["matched"], len(items))
                self.assertEqual("examples" in run, suite == "public")
