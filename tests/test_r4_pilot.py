"""R4-01 public regression records, control boundaries and disposable trial lifecycle."""

import argparse
from contextlib import nullcontext
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import aetheros_humanize as pilot
from scripts import aetheros_trial as trial


EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence/r4-01"


def read(name):
    return json.loads((EVIDENCE / name).read_bytes())


class PilotTests(unittest.TestCase):
    def test_public_pair_reproduces_same_task_twice(self):
        record = read("humanize.json")
        self.assertEqual(record["mode"], "upstream_regression")
        self.assertEqual(record["network"], "none")
        self.assertEqual(record["model_calls"], 0)
        self.assertEqual(record["inputs"], pilot.PROBES)
        self.assertEqual(record["licence_sha256"], pilot.LICENSE)
        self.assertEqual(record["test_sha256"], pilot.TEST)
        runs = record["runs"]
        self.assertEqual([r["commit"] for r in runs], [pilot.PARENT, pilot.FIX] * 2)
        self.assertEqual(len({r["run_id"] for r in runs}), 4)
        self.assertEqual(len({r["collection_sha256"] for r in runs}), 1)
        self.assertEqual(len({r["revision"] for r in runs}), 2)
        for i, row in enumerate(runs):
            self.assertEqual(row["tree"], pilot.TREES[row["commit"]])
            self.assertEqual(row["observed"], pilot.NEW if i % 2 else pilot.OLD)
            self.assertEqual((row["passed"], row["total"]), (20 if i % 2 else 18, 20))
            self.assertEqual(row["revision"], runs[i % 2]["revision"])
            self.assertEqual(len(row["failed_nodeids"]), 0 if i % 2 else 2)

    def test_missing_repo_does_not_create_or_fetch_objects(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pilot.subprocess, "run") as git:
            git.return_value.stdout = b"tree 0\nparent wrong\n"
            with self.assertRaisesRegex(ValueError, "parent"):
                pilot.snapshot_files(Path(tmp), pilot.FIX)
            self.assertEqual(git.call_count, 1)
            self.assertEqual(git.call_args.kwargs["env"]["GIT_ALLOW_PROTOCOL"], "")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_runner_errors_and_arbitrary_failures_do_not_count_as_reproductions(self):
        ids = [f"upstream.py::test_fractional[{i}]" for i in range(20)]
        data = dict(
            pytest="9.2.0",
            errors=[],
            python="3.12",
            observed=pilot.OLD,
            calls=[[n, "failed" if i < 2 else "passed"] for i, n in enumerate(ids)],
            exit=1,
        )
        for changes, reason in (
            ({}, "wrong_failures"),
            ({"errors": ["setup"]}, "runner"),
            ({"calls": data["calls"][:-1]}, "collection"),
            ({"calls": [data["calls"][0]] * 20}, "collection"),
            ({"observed": pilot.NEW}, "unexpected_behavior"),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                pilot.assess(data | changes, pilot.PARENT)
        with self.assertRaisesRegex(ValueError, "nodeids"):
            pilot.assess(
                data | dict(calls=[[n, "passed"] for n in ids], exit=0, observed=pilot.NEW),
                pilot.FIX,
            )


class TrialTests(unittest.TestCase):
    def test_control_and_local_records_keep_human_metrics_unknown(self):
        scripted, local = read("controls.json"), read("local.json")
        for doc in (scripted, local):
            self.assertEqual(doc["human"], trial.HUMAN)
            self.assertEqual(doc["human"]["participants"], 0)
        self.assertEqual([r["card"] for r in scripted["runs"]], list("ABBA"))
        self.assertEqual(scripted["model_calls"], 0)
        for r in scripted["runs"] + [local["run"]]:
            self.assertTrue(r["empty_start"] and r["revoked"] and r["removed"])
        for row in scripted["runs"]:
            bad = row["card"] == "A"
            case = trial.TASKS["config" if bad else "pagination"]
            candidate = case.first if bad else case.reference
            self.assertEqual(row["candidate_sha256"], sha256(candidate.encode()).hexdigest())
            self.assertEqual(row["issue"], trial.CARDS[row["card"]])
            self.assertEqual(
                (row["status"], row["receipts"], row["dispatches"]),
                ("denied", 1, 0) if bad else ("published", 3, 3),
            )
            score = row["control_grade"]
            self.assertEqual(score["matched"] == score["total"], not bad)
        live = local["run"]
        self.assertEqual(live["verdict"], "scripted_accept")
        self.assertEqual(live["ledger"]["model_calls"], 1)
        self.assertTrue(live["checks"]["clean_index"])
        for name, n in [("development", 3), ("independent", 5)]:
            grade = live["checks"][name]
            self.assertEqual((grade["matched"], grade["total"]), (n, n))

    def test_exception_revokes_login_and_deletes_state(self):
        args = argparse.Namespace(agent=False, image_id="", test_image_id="", hermes_python="")

        def grant(profile, path):
            profile.data_dir.mkdir()
            path.write_text("synthetic")
            return {"credential_id": "demo"}

        credentials = Mock()
        credentials.authenticate.side_effect = trial.ApprovalError("authentication_required", 401)
        with (
            patch.object(trial, "provision", side_effect=grant),
            patch.object(trial, "open_credentials", return_value=(nullcontext(), credentials)),
            patch.object(trial, "server", return_value=nullcontext()),
            patch.object(trial, "running", return_value=nullcontext()),
            patch.object(trial.HTTPPeer, "request", return_value=(200, {}, {"workflows": []})),
        ):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                with trial.private_host(args) as (_, root, _):
                    self.assertFalse((root.parent / "login").exists())
                    raise RuntimeError("interrupted")
            self.assertFalse(root.parent.exists())
            credentials.revoke.assert_called_once_with("demo")
            credentials.authenticate.assert_called_once_with("synthetic")

    def test_bad_download_is_removed_without_emitting_raw_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "temporary"
            path.write_text("private sample")
            item = Mock(suggested_filename="aetheros-patch.json")
            item.path.return_value = path
            with patch("builtins.print") as printed, patch.object(trial, "verify") as verifier:
                trial.recheck_download(item, "image")
            item.delete.assert_called_once()
            verifier.assert_not_called()
            self.assertNotIn("private sample", str(printed.call_args_list))
