"""The independent judge is exercised with public inputs and a temporary receipt only."""

from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import aetheros_retrieval_ablation as cli
from scripts.ci import paired_judge as judge


class JudgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.public = cli.report.development()
        cls.payload = cli.report.payload(cls.public)
        cls.data = cli.worker.measure(json.loads(cls.payload), "SL", None)
        cls.freeze = {"candidate": "L", "commitment": cli.split.check("check")["commitment"],
                      "development_p95_us": 120.5}

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_independent_process_only_after_durable_commit_and_no_private_fields(self):
        original = cli._judge
        observed = []

        def check(job):
            path = Path(job["rankings"])
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), job["rankings_sha256"])
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o400)
            self.assertEqual(cli.read(path)["rankings"], self.data["rankings"])
            observed.append(job)
            return original(job)

        with patch.object(cli, "_judge", side_effect=check), patch.object(
                cli.container, "run", return_value=(cli.encode(self.data), {})) as run:
            result = cli._compare(self.root, self.freeze, self.payload, {})
            self.assertEqual(run.call_args.kwargs["plan"], "SL")
        self.assertEqual(len(observed), 1)
        self.assertEqual(result["split"], "development")
        self.assertEqual(result["summary"]["L"]["full_queries"], 9)
        self.assertEqual(result["summary"]["S"]["full_queries"], 8)
        self.assertEqual(result["decision"]["recommended"], "L")
        for word in ("src/", "family_id", "revision", "rows", "vectors", self.public[0]["id"]):
            self.assertNotIn(word, json.dumps(result))
        path = self.root / "rankings.json"
        path.chmod(0o600)
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            judge.judge(observed[0])

    def test_missing_extra_or_modified_slots_blocked_before_judging(self):
        for change in ("missing", "extra", "digest", "incomplete", "bad_status", "model"):
            data = deepcopy(self.data)
            item = data["rankings"][0]
            if change == "missing":
                del item["L"]
            elif change == "extra":
                item["D"] = item["L"]
            elif change == "digest":
                item["L"]["digest"] = "a"*64
            elif change == "incomplete":
                data["rankings"].pop()
            elif change == "model":
                data["vectors"] = {}
            else:
                item["S"]["status"] = "skipped"
            with self.subTest(change=change), patch.object(cli, "_judge") as spy, patch.object(
                    cli.container, "run", return_value=(cli.encode(data), {})):
                with self.assertRaises(ValueError):
                    cli._compare(self.root, self.freeze, self.payload, {})
                spy.assert_not_called()

    def test_rehashed_wrong_revision_or_wrong_range_still_rejected(self):
        for field, value in (("revision", "a"*64), ("start", 0), ("sha256", "b"*64)):
            ranked = deepcopy(self.data["rankings"])
            slot = next(item["L"] for item in ranked if item["L"]["candidates"])
            slot["candidates"][0][field] = value
            slot["digest"] = cli.digest(slot["candidates"])
            with self.assertRaises(ValueError):
                judge.paired(self.public, ranked, "L")

    def test_including_errors_empty_and_timeout_with_zero_denominator(self):
        ranked = deepcopy(self.data["rankings"])
        for i, item in enumerate(ranked):
            item["L"].update(candidates=[], digest=cli.digest([]), status=("ok", "error", "timeout")[i % 3])
        result = judge.aggregate(judge.paired(self.public, ranked, "L"), self.freeze,
                                 "f"*64, split_name="development")
        summary = result["summary"]["L"]
        self.assertEqual((summary["empty"], summary["timeout"], summary["error"]), (8, 8, 8))
        self.assertEqual(summary["macro_recall"], 0)
        self.assertIsNone(summary["precision"])
        self.assertEqual(result["decision"]["recommended"], "S")
        self.assertEqual(result["pairs"]["losses"] + result["pairs"]["ties"], 12)

    def test_aggregate_allowlist_and_decision_recomputed(self):
        stats = judge.paired(self.public, self.data["rankings"], "L")
        original = judge.aggregate(stats, self.freeze, "a"*64, split_name="holdout")
        for key in ("rows", "family", "decision", "pairs", "digest", "stage"):
            changed = deepcopy(original)
            if key == "rows":
                changed["rows"] = []
            elif key == "family":
                changed["summary"]["S"]["family_id"] = "x"
            elif key == "decision":
                changed["decision"]["recommended"] = "S"
            elif key == "pairs":
                changed["pairs"]["ties"] += 1
            elif key == "digest":
                changed["freeze_sha256"] = "b"*64
            else:
                changed["summary"]["L"]["top3_hits"] = 31
            with self.subTest(key=key), self.assertRaises(ValueError):
                cli._verify_aggregate(changed, self.freeze, "holdout")

    def test_failed_open_cannot_be_repeated_or_redirected_in_custody(self):
        source = self.root / "mock"
        source.write_bytes(b"invalid")
        source.chmod(0o400)
        with patch.object(cli, "replay", return_value=({}, {}, self.freeze)), patch.object(
                cli, "_ready", return_value={}), patch.object(cli, "_check_freeze_commit"), patch.object(
                cli, "_project", side_effect=ValueError) as project, patch.object(cli, "_compare") as run:
            with self.assertRaises(ValueError):
                cli.holdout(source)
            with self.assertRaises(FileExistsError):
                cli.holdout(source)
            project.assert_called_once()
            run.assert_not_called()
        alias = self.root / "indirection"
        alias.symlink_to(source)
        with self.assertRaises(ValueError):
            cli._claim(alias, self.freeze)

    def test_judge_checks_opening_and_consumes_the_receipt_before_labels(self):
        private = self.root / "mock"
        private.write_bytes(b"not an actual split")
        private.chmod(0o400)
        folder = cli._claim(private, self.freeze)
        path = folder / "rankings.json"
        signature = cli._save(path, {"freeze_sha256": cli.digest(self.freeze), **self.data})
        job = {"rankings": str(path), "private_file": str(private), "freeze": self.freeze,
               "rankings_sha256": signature}
        with patch.object(cli.split, "read_private", side_effect=ValueError) as reader:
            with self.assertRaises(ValueError):
                judge._consume({**job, "freeze": dict(self.freeze, candidate="D")})
            with self.assertRaises(ValueError):
                judge.judge(job)
            with self.assertRaises(FileExistsError):
                judge.judge(job)
            reader.assert_called_once_with(private)
        self.assertEqual((folder / "scoring").read_text(), signature)

    def test_bad_input_silent_block_no_path_or_attempt(self):
        output = StringIO()
        with redirect_stdout(output), patch.object(cli.signal, "signal"), patch.object(
                cli, "_claim", side_effect=AssertionError) as claim:
            self.assertEqual(cli.main(["holdout", "--unknown", "DO_NOT_LOG"]), 1)
            claim.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()), {"status": "blocked"})
