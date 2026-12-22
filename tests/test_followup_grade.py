"""Synthetic ten-slot follow-up. No real repository, model, container or prior run files."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from aetheros.history import followup_grade, pair_score
from aetheros.history.snapshot import digest


class FollowupGradeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.folder, self.output = root / "input", root / "output"
        self.folder.mkdir()
        self.approved = "a"*64
        self.frozen, self.patches = {"results": []}, []
        for i, slot in enumerate(pair_score.schedule()):
            if i == 1:
                row = dict(slot=slot, status="unknown", partial={})
                raw = None
            else:
                raw = b"synthetic patch" if i in (0, 2, 8, 9) else None
                prop = dict(status="proposed" if raw else "stopped", calls=1, elapsed_ms=10,
                            usage={"total_tokens": 41}, located=bool(raw),
                            patch_sha256=digest(raw) if raw else None,
                            candidate_sha256="b"*64 if raw else None)
                row = dict(slot=slot, trace={}, proposal=prop)
            self.patches.append(raw)
            self.frozen["results"].append(row)
        self.validate = Mock(return_value=(self.frozen, self.patches))
        self.enterContext(patch.dict(sys.modules, {
            "aetheros.history.pair_followup": SimpleNamespace(validate=self.validate)}))
        keys = [s["case"] for s in pair_score.schedule()[::2]]
        cases = [dict(case=dict(key=k, parent=dict(commit="c"*40, tree="d"*40)),
                      backend_digest="backend") for k in keys]
        groups = [dict(id=k, runs=[dict(suite="native", collection_sha256="collection")])
                  for k in keys]
        results = [dict(id=k, scores=dict(native={"total": 1}, independent={"total": 1}))
                   for k in keys]
        self.enterContext(patch.object(followup_grade.pair_protocol, "inputs", return_value=(
            {"cases": cases}, dict(groups=groups, summary=dict(results=results)))))
        self.dispatch = self.enterContext(patch.object(followup_grade.pair_judge, "grade"))

    def run_batch(self):
        return followup_grade.judge(None, self.folder, self.approved, self.output)

    def receipt(self, key):
        def checks():
            return [dict(suite=s, backend_digest="backend", revision="a"*64,
                         collection_sha256="collection", observed_sha256="1"*64,
                         run_id=str(uuid4()), duration_ms=1, matched=1, total=1)
                    for s in ("native", "independent")]

        return dict(key=key, applied=True, status="passed", parent="c"*40, parent_tree="d"*40,
                    candidate_tree="e"*40, after=checks(), clean=checks(),
                    candidate_sha256="b"*64, patch_sha256=digest(b"synthetic patch"))

    def test_timeout_and_error_do_not_cancel_remaining_slots_or_leak_details(self):
        self.dispatch.side_effect = [TimeoutError("private"), ValueError("private"),
                                     self.receipt("C1"), self.receipt("C1")]
        report = self.run_batch()
        self.assertEqual(self.dispatch.call_count, 4)
        self.assertEqual(report["summary"]["denominator"], 5)
        self.assertEqual(report["summary"]["valid_pairs"], 1)
        self.assertEqual(report["summary"]["fixed_grid"]["both"], 1)
        self.assertEqual(report["grades"][0]["error"], "timeout")
        self.assertEqual(report["grades"][2]["error"], "execution_error")
        self.assertEqual(report["rows"][0]["status"], "unknown")
        self.assertEqual(report["rows"][0]["tokens"], 41)
        self.assertIsNone(report["rows"][1]["tokens"])
        self.assertIsNone(report["grades"][1])
        self.assertTrue((self.folder / "grading.json").is_file())
        self.assertFalse((self.output / "grading.json").exists())
        self.assertFalse((self.output / "H1-B.started").exists())
        self.assertEqual(json.loads((self.output / "C1-B.started").read_bytes()),
                         report["grades"][-1]["approval"])
        self.assertEqual(json.loads((self.output / "report.json").read_bytes()), report)
        self.assertFalse(any(b"private" in p.read_bytes() for p in self.output.iterdir()))
        self.assertEqual(followup_grade.score(self.frozen, self.approved, report["grades"]),
                         {k: report[k] for k in ("rows", "summary")})
        self.output = self.output.with_name("other")
        with self.assertRaises(FileExistsError):
            self.run_batch()
        self.assertEqual(self.dispatch.call_count, 4)

    def test_approval_candidate_and_error_are_bound_during_replay(self):
        self.dispatch.side_effect = [RuntimeError, RuntimeError, self.receipt("C1"), self.receipt("C1")]
        actual = self.run_batch()["grades"]
        for alter in (lambda g: g[0].update(error="private"),
                      lambda g: g[2].update(approval=g[0]["approval"]),
                      lambda g: g[9]["receipt"].update(parent="0"*40),
                      lambda g: g.pop(),
                      lambda g: g.__setitem__(1, g[0])):
            bad = deepcopy(actual)
            alter(bad)
            with self.assertRaises(ValueError):
                followup_grade.score(self.frozen, self.approved, bad)

    def test_last_patch_drift_stops_before_first_dispatch(self):
        self.patches[-1] = b"changed"
        with self.assertRaisesRegex(ValueError, "changed candidate"):
            self.run_batch()
        self.dispatch.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertFalse((self.folder / "grading.json").exists())

    def test_validation_failure_or_interrupt_does_not_dispatch_again(self):
        self.validate.side_effect = ValueError("invalid batch")
        with self.assertRaises(ValueError):
            self.run_batch()
        self.dispatch.assert_not_called()
        self.validate.side_effect = None
        self.dispatch.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_batch()
        self.assertTrue((self.output / "H1-A.started").exists())
        self.assertFalse((self.output / "report.json").exists())
        self.output = self.output.with_name("other")
        with self.assertRaises(FileExistsError):
            self.run_batch()
        self.dispatch.assert_called_once()
