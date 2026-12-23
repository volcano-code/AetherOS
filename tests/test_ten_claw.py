"""Check the blinded AutoResearchClaw fixtures without checking out or running upstream code."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from aetheros.history import holdout_v4, reserve_cases, ten_support
from aetheros.history.ten_claw import cohort
from aetheros.ledger.models import canonical_json


class ClawHistoryTests(unittest.TestCase):
    def setUp(self):
        self.cases = cohort()
        self.execute = self.enterContext(patch.object(ten_support.runner, "execute"))
        self.module = b"raise RuntimeError('must not be imported on the host')\n"

    def test_disjoint_revisions_sources_and_issue_boundaries(self):
        self.assertEqual([c.key for c in self.cases], ["T08", "T09", "T10"])
        old = (*holdout_v4.cohort(), *reserve_cases.cohort())
        revisions = {v.commit for c in old for v in (c.parent, c.fixed)}
        paths = {p for c in old for p in (c.path, *c.others)}
        for c in self.cases:
            self.assertEqual(c.repository, holdout_v4.CLAW)
            self.assertRegex(c.license_sha256, "^[a-f0-9]{64}$")
            sources = {c.path, *c.others}
            self.assertEqual(len(sources), 5)
            self.assertFalse(paths & sources)
            paths.update(sources)
            for version in (c.parent, c.fixed):
                self.assertNotIn(version.commit, revisions)
                revisions.add(version.commit)
                self.assertNotIn(version.commit, c.issue)
            self.assertNotIn(c.symbol.split(".")[-1], c.issue)
            self.assertNotIn(c.path, c.issue)
            self.assertIsNone(c.native)
        self.execute.assert_not_called()

    def test_private_examples_must_be_new_and_may_not_shadow_source(self):
        for c in self.cases:
            c.check_split()
            for name in ("regression", "independent"):
                rows = [c.examples["public"][1], *c.examples[name][1:]]
                with self.assertRaisesRegex(ValueError, "overlapping"):
                    replace(c, examples={**c.examples, name: rows}).check_split()
            with self.assertRaisesRegex(ValueError, "shadowed"):
                replace(c, stubs={c.target: b""}).check_split()
        self.execute.assert_not_called()

    def test_public_feedback_is_per_input_and_private_observations_stay_private(self):
        for c in self.cases:
            self.execute.reset_mock()
            outcomes = [[canonical_json(value) for _, value in c.examples[suite]]
                        for suite in ("public", "regression", "independent")]
            outcomes[0][0] = "error:TypeError"
            self.execute.side_effect = [(values, {}) for values in outcomes]
            public = c.probe(self.module)
            private = c.assess(self.module, None)
            self.assertEqual(public["matched"], public["total"]-1)
            self.assertEqual(public["examples"][0]["actual"], "error:TypeError")
            self.assertFalse(public["examples"][0]["passed"])
            self.assertEqual([x["input"] for x in public["examples"]],
                             [canonical_json(x) for x, _ in c.examples["public"]])
            self.assertEqual([s["suite"] for s in private], ["regression", "independent"])
            self.assertEqual(len({s["collection_sha256"] for s in [public, *private]}), 3)
            for result in private:
                self.assertNotIn("examples", result)
                self.assertEqual(result["matched"], result["total"])
            self.assertEqual(self.execute.call_count, 3)
            for invocation in self.execute.call_args_list:
                image, files, target = invocation.args
                self.assertEqual((image, target, files[target]),
                                 (ten_support.PYTEST_IMAGE, c.target, self.module))
                script = files["independent.py"]
                compile(script, "<driver>", "exec", dont_inherit=True)
                self.assertNotIn(b"expected", script)

    def test_rejects_malformed_or_truncated_telemetry(self):
        for c in self.cases:
            with self.assertRaises(ValueError):
                c.assess(self.module, b"unapproved")
            for observed in ([], ["ok"], ["ok", None, "ok"], ["ok", "x"*1025, "ok"]):
                self.execute.return_value = observed, {}
                with self.assertRaises(ValueError):
                    c.probe(self.module)
