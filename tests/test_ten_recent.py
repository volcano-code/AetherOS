"""Offline contracts for the four recent-history fixtures. No upstream code is executed."""
from ast import literal_eval
from dataclasses import replace
import unittest
from unittest.mock import patch

from aetheros.history import holdout, holdout_v3, holdout_v4, reserve_cases, ten_support
from aetheros.history.pilot import TASKS
from aetheros.history.ten_recent import cohort
from aetheros.ledger.models import canonical_json


class RecentHistoryTests(unittest.TestCase):
    def test_all_targets_are_new_and_localization_is_blind(self):
        old = (*holdout.cohort(), *holdout_v3.cohort(), *holdout_v4.cohort(), *reserve_cases.cohort())
        revisions = {r.commit for c in old for r in (c.parent, c.fixed)} | {t.parent for t in TASKS}
        previous_files = {path for c in old for path in (c.path, *c.others)}
        cases = cohort()
        self.assertEqual([c.key for c in cases], ["T01", "T02", "T03", "T04"])
        self.assertEqual(len({c.pr for c in cases}), 4)
        self.assertEqual(len({c.path for c in cases}), 4)
        self.assertEqual(len({r.commit for c in cases for r in (c.parent, c.fixed)}), 8)
        for c in cases:
            self.assertEqual(c.repository, holdout_v4.COMFY)
            self.assertNotIn(c.path, previous_files)
            self.assertTrue(revisions.isdisjoint({c.parent.commit, c.fixed.commit}))
            self.assertEqual(len({c.path, *c.others}), 5)
            for hidden in (c.path, c.symbol.split(".")[-1], c.fixed.commit, c.parent.commit, str(c.pr)):
                self.assertNotIn(hidden, c.issue)

    def test_floating_pixel_padding_preserves_canonical_numeric_type(self):
        # This is only our local stand-in. No Git blobs or generated code are loaded.
        namespace = {}
        stub = cohort()[1].stubs["src/torch.py"]
        exec(compile(stub, "<local pixel stand-in>", "exec"), namespace)
        pixel = namespace["Pixel"]([0.2, 0.5, 0.8])
        pad = namespace["pad"]
        for fill in (1, 1.0):
            direct = pad(pixel, (0, 1), value=fill)
            assigned = pad(pixel, (0, 1))
            assigned[..., -1] = fill
            self.assertEqual(canonical_json(direct.values), canonical_json(assigned.values))
        self.assertEqual(canonical_json(pad(pixel, (0, 1)).values), "[0.2,0.5,0.8,0.0]")
        self.assertEqual(canonical_json(pad(pixel, (0, 1), value=None).values), "[0.2,0.5,0.8,0.0]")

    def test_partition_overlap_and_shadowing_rejected(self):
        for c in cohort():
            c.check_split()
            for side in ("regression", "independent"):
                for row in (c.examples["public"][0], c.examples[side][-1]):
                    leaked = {**c.examples, side: [row, *c.examples[side][1:]]}
                    with self.assertRaises(ValueError):
                        replace(c, examples=leaked).check_split()
            with self.assertRaises(ValueError):
                replace(c, stubs={**c.stubs, c.target: b"replacement"}).check_split()

    @patch.object(ten_support.runner, "execute")
    def test_only_one_split_enters_each_execution(self, run):
        module = b"raise AssertionError('do not run on host')\n"
        for c in cohort():
            run.reset_mock()
            run.side_effect = [
                ([canonical_json(want) for _, want in c.examples[name]], {})
                for name in ("public", "regression", "independent")
            ]
            public = c.probe(module)
            private = c.assess(module, None)
            self.assertEqual(len(public["examples"]), len(c.examples["public"]))
            self.assertTrue(all("examples" not in r for r in private))
            self.assertEqual(len({r["collection_sha256"] for r in [public, *private]}), 3)
            for call, receipt in zip(run.call_args_list, [public, *private], strict=True):
                image, files, target = call.args
                self.assertEqual((image, target, files[target]), (ten_support.PYTEST_IMAGE, c.target, module))
                driver = files["independent.py"]
                compile(driver, "<isolated>", "exec", dont_inherit=True)
                self.assertNotIn(b"expected", driver)
                inputs = literal_eval(driver.splitlines()[0].decode().split("=", 1)[1].strip())
                self.assertEqual(inputs, tuple(x for x, _ in c.examples[receipt["suite"]]))
                self.assertEqual(receipt["matched"], len(inputs))
                for source, content in c.stubs.items():
                    compile(content, source, "exec", dont_inherit=True)

    @patch.object(ten_support.runner, "execute")
    def test_wrong_or_incomplete_observations_never_pass(self, run):
        for c in cohort():
            outcomes = [canonical_json(want) for _, want in c.examples["public"]]
            run.return_value = (outcomes[1:], {})
            with self.assertRaises(ValueError):
                c.probe(b"module")
            run.return_value = (["null", *outcomes[1:]], {})
            public = c.probe(b"module")
            self.assertFalse(public["examples"][0]["passed"])
            self.assertEqual(public["matched"], len(outcomes)-1)
