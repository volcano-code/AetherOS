"""Supplement fixture contracts. Uses neither a repository nor an inference host."""
import ast
from dataclasses import replace
import unittest
from unittest.mock import patch

from aetheros.history import (
    holdout, holdout_v3, holdout_v4, reserve_cases, ten_claw, ten_older, ten_recent, ten_support,
)
from aetheros.history.path_recent import cohort
from aetheros.history.pilot import TASKS
from aetheros.ledger.models import canonical_json


class FreshHistoryTests(unittest.TestCase):
    def test_disjoint_targets_and_commit_history(self):
        prior = [c for group in (holdout, holdout_v3, holdout_v4, reserve_cases,
                                 ten_recent, ten_older, ten_claw) for c in group.cohort()]
        used = {r.commit for c in prior for r in (c.parent, c.fixed)} | {t.parent for t in TASKS}
        paths = {p for c in prior for p in (c.path, *c.others)}
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["U01", "U02", "U03", "U04"])
        self.assertEqual(len({c.path for c in cases}), 4)
        self.assertEqual(len({c.symbol for c in cases}), 4)
        self.assertEqual(len({c.pr for c in cases}), 4)
        self.assertEqual(len({r.commit for c in cases for r in (c.parent, c.fixed)}), 8)
        for c in cases:
            self.assertGreaterEqual(c.pr, 9000)
            self.assertEqual(c.repository, holdout_v4.COMFY)
            self.assertNotIn(c.path, paths)
            self.assertTrue(used.isdisjoint({c.parent.commit, c.fixed.commit}))
            self.assertEqual(len({c.path, *c.others}), 5)
            self.assertNotIn(c.symbol.split(".")[-1], c.issue)
            self.assertNotIn(c.path, c.issue)
            self.assertNotIn(c.fixed.commit, c.issue)
            self.assertNotIn(c.target, c.stubs)

    def test_normal_module_import_keeps_source_locations(self):
        for c in cohort():
            tree = ast.parse(c.script)
            imports = {node.module + "." + a.name for node in tree.body if isinstance(node, ast.ImportFrom)
                       for a in node.names}
            module = c.path.removesuffix(".py").replace("/", ".")
            self.assertTrue(any(k == module or k.startswith(module+".") for k in imports))
            names = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertTrue(names.isdisjoint({"exec", "compile", "eval"}))
            self.assertTrue(any(isinstance(n, ast.FunctionDef) and n.name == "call" for n in tree.body))
            for path, raw in c.stubs.items():
                compile(raw, path, "exec", dont_inherit=True)

    def test_disjoint_inputs_and_result_types(self):
        for c in cohort():
            c.check_split()
            for rows in c.examples.values():
                for x, y in rows:
                    self.assertLessEqual(len(canonical_json(y).encode()), 1024)
                    if c.key == "U01":
                        self.assertIs(type(y), int)
                    elif c.key == "U02":
                        for group in y.values():
                            for line in group:
                                for row in line:
                                    self.assertEqual(len(row), 3 if x["word_ids"] else 2)
                                    self.assertIs(type(row[1]), float)
                    elif c.key == "U03":
                        self.assertEqual(y[1], 1)
                    else:
                        self.assertEqual(sum(n for n, *_ in x), len(y["input_images"]))
                        self.assertEqual(len(y["images"]), 1)
            reused = {**c.examples, "independent": [c.examples["public"][0], *c.examples["independent"]]}
            with self.assertRaises(ValueError):
                replace(c, examples=reused).check_split()

    @patch.object(ten_support.runner, "execute")
    def test_only_public_probe_returns_examples(self, run):
        for c in cohort():
            run.reset_mock()
            module = b"raise AssertionError('never import on host')\n"
            run.side_effect = [
                ([canonical_json(want) for _, want in c.examples[name]], {})
                for name in ("public", "regression", "independent")
            ]
            results = [c.probe(module), *c.assess(module, None)]
            self.assertEqual(len({r["collection_sha256"] for r in results}), 3)
            for result, invocation in zip(results, run.call_args_list, strict=True):
                image, files, target = invocation.args
                self.assertEqual(image, ten_support.PYTEST_IMAGE)
                self.assertEqual(files[target], module)
                self.assertEqual("examples" in result, result["suite"] == "public")
                script = files["independent.py"]
                compile(script, "<isolated>", "exec", dont_inherit=True)
                self.assertNotIn(b"independent =", script)
                inputs = ast.literal_eval(script.splitlines()[0].decode().split("=", 1)[1].strip())
                self.assertEqual(inputs, tuple(x for x, _ in c.examples[result["suite"]]))
                self.assertEqual(result["matched"], len(inputs))
