"""Offline synthetic Git changes. Neither Docker nor an upstream repository is used."""

from dataclasses import replace
import difflib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import admit_humanize, admit_runner, pair_judge
from aetheros.history.admit_catalog import CASES, HUMANIZE, PYTEST_IMAGE
from aetheros.history.repository import Revision
from aetheros.history.snapshot import digest

BEFORE = b"def demo(items):\n    return str(items[0])\n"
AFTER = b'def demo(items):\n    if not items:\n        return ""\n    return str(items[0])\n'
TARGET = "src/humanize/lists.py"
DIFF = b"".join(difflib.diff_bytes(difflib.unified_diff, BEFORE.splitlines(True),
                                  AFTER.splitlines(True), b"a/" + TARGET.encode(),
                                  b"b/" + TARGET.encode()))


class PairJudgeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "humanize.git"
        self.source.mkdir()
        self.git("init", "--template=", "--object-format=sha1", "-q")
        self.profile = replace(HUMANIZE, license_sha256=digest(b"sample"))
        (self.source / "LICENCE").write_bytes(b"sample")
        for path in (*self.profile.readable, "tests/test_lists.py"):
            file = self.source / path
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(BEFORE)
        parent = self.commit()
        (self.source / TARGET).write_bytes(AFTER)
        self.case = replace(CASES[0], repository=self.profile, parent=parent, fixed=self.commit())
        (self.source / TARGET).write_bytes(b"unrelated local edits")
        pilot = replace(pair_judge.TASKS[0], parent=parent.commit, tree=parent.tree, target=TARGET,
                        license_sha=self.profile.license_sha256, paths=self.profile.readable,
                        blob=self.git("rev-parse", parent.commit + ":" + TARGET),
                        source_sha=digest(BEFORE))
        self.enterContext(patch.object(pair_judge, "TASKS", (pilot,)))
        self.enterContext(patch.object(admit_runner, "execute",
                                       side_effect=AssertionError("no Docker")))
        self.assess = self.enterContext(patch.object(type(pilot), "assess", side_effect=self.pilot))
        self.args = dict(key="P0", repo=self.source, patch=DIFF, candidate_sha256=digest(AFTER),
                         protocol=None, admission=None)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=self.source, env=dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1",
                                      GIT_CONFIG_GLOBAL="/dev/null", GIT_ALLOW_PROTOCOL=""),
        ).decode().strip()

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "-qm", "synthetic")
        return Revision(self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^{tree}"))

    def pilot(self, repo, module, suite, original):
        self.assertEqual((repo, module, original), (self.source, AFTER, False))
        return dict(suite=suite, matched=1, total=1, run_id=str(uuid4()), duration_ms=1,
                    observed_sha256=digest(module))

    def test_pilot_reapplies_in_new_git_index_and_preserves_dirty_source(self):
        with patch.object(pair_judge, "_apply", wraps=pair_judge._apply) as apply:
            r = pair_judge.grade(**self.args)
        self.assertEqual(r["status"], "passed")
        self.assertEqual(apply.call_count, 2)
        self.assertEqual(r["candidate_tree"], self.case.fixed.tree)
        self.assertEqual(r["patch_sha256"], digest(DIFF))
        self.assertEqual([row["suite"] for row in r["after"]], ["native", "independent"])
        self.assertNotIn(str(self.root), json.dumps(r))
        self.assertEqual(self.assess.call_count, 4)
        self.assertEqual((self.source / TARGET).read_bytes(), b"unrelated local edits")

    def test_wrong_digest_scope_or_noncanonical_patch_never_runs(self):
        for change in (dict(patch=b""), dict(candidate_sha256="0"*64),
                       dict(patch=DIFF.replace(b"lists.py", b"number.py")),
                       dict(patch=DIFF + DIFF), dict(patch=DIFF + b"unapproved trailer\n"),
                       dict(patch=DIFF.replace(b"str(items", b"str(other"))):
            with self.subTest(change=change):
                r = pair_judge.grade(**dict(self.args, **change))
                self.assertEqual((r["status"], r["applied"]), ("invalid", False))
        self.assess.assert_not_called()

    def test_failure_and_rerun_disagreement_do_not_pass(self):
        for i, status in enumerate(("native_failed", "independent_failed", "recheck_failed")):
            rows = [self.pilot(self.source, AFTER, s, False)
                    for s in ["development", "independent"] * 2]
            rows[i]["matched"] = 0
            self.assess.side_effect = rows
            result = pair_judge.grade(**self.args)
            self.assertEqual(result["status"], status)
            self.assertEqual(len(result["clean"]), 2 if i == 2 else 0)

    def test_duplicate_observation_or_interruption_propagates(self):
        one = self.pilot(self.source, AFTER, "development", False)
        self.assess.side_effect = [one, one]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            pair_judge.grade(**self.args)
        self.assess.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            pair_judge.grade(**self.args)

    def test_admitted_case_binds_collection_and_reuses_isolated_drivers(self):
        self.enterContext(patch.object(pair_judge, "CASES", (self.case,)))
        self.enterContext(patch.object(pair_judge, "replay", return_value={"single_file": ["H1"]}))
        self.enterContext(patch.dict(admit_runner.CONTRACTS, {self.profile: admit_humanize}))
        spec, *_ = admit_runner.prepare(self.case, self.root, PYTEST_IMAGE)
        name = spec["selectors"][0]
        native = dict(suite="native", total=1, collection_sha256=admit_runner.fingerprint([name]))
        admission = dict(protocol_sha256="a"*64, groups=[dict(id="H1", runs=[native])])
        args = dict(self.args, key="H1", repo=self.root, protocol={"cases": [spec]},
                    admission=admission)

        def run(image, files, target):
            self.assertEqual((image, target, files[target]), (PYTEST_IMAGE, TARGET, AFTER))
            data = (admit_humanize.EXPECTED["H1"] if "independent.py" in files else
                    dict(pytest="9.2.0", errors=[], exit=0, calls=[[name, "passed"]]))
            return data, dict(run_id=str(uuid4()), duration_ms=2)

        with patch.object(admit_runner, "execute", side_effect=run) as execute:
            result = pair_judge.grade(**args)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(execute.call_count, 4)
            self.assertEqual(result["after"][1]["total"], len(admit_humanize.EXPECTED["H1"]))
            native["collection_sha256"] = "0"*64
            with self.assertRaisesRegex(ValueError, "collection"):
                pair_judge.grade(**args)
            spec["native_sha256"] = "0"*64
            with self.assertRaisesRegex(ValueError, "inputs"):
                pair_judge.grade(**args)

    def test_multi_file_admission_rejected_before_checkout(self):
        evidence = Path(__file__).resolve().parents[1] / "docs/evidence/r4-04"
        with self.assertRaisesRegex(ValueError, "single-file"):
            pair_judge.grade(**dict(self.args, key="C2",
                                    protocol=json.loads((evidence / "protocol.json").read_bytes()),
                                    admission=json.loads((evidence / "report.json").read_bytes())))
