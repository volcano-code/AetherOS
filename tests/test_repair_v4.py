"""Exercise live and replay paths without invoking the model or Docker."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import function_search, repair_v4 as a
from aetheros.history.snapshot import digest
from test_repair_v2 import EDIT, PICK, SMALL, evidence, simulated

PIN = "a"*64
CORRECT = dict(action="edit", start="2", end="2", replacement="return a + b")
WRONG = dict(CORRECT, replacement="return a")
IDEA = dict(failed_assumption="ignoring b", evidence="2+3 differs",
            alternative="keep both operands on line 2")


def receipt(values):
    examples = [dict(input=item, expected=x, actual=y, passed=x == y)
                for item, x, y in zip(["2,3", "1,0"], ["5", "1"], values, strict=True)]
    return dict(suite="public", revision="d"*64, run_id=str(uuid4()), duration_ms=0,
                collection_sha256=PIN, total=2, matched=sum(x["passed"] for x in examples),
                examples=examples, observed_sha256=a.fingerprint(examples),
                backend_digest=a.DockerTestBackend(a.PYTEST_IMAGE).digest)


class Fake:
    key = "Mock"

    def inputs(self, repo):
        return SMALL

    def assess(self, *args):
        raise AssertionError("private verdict used during generation")

    def apply(self, repo, diff, sha):
        line, = [s[1:] for s in diff.splitlines(True) if s.startswith(b"+    return")]
        module = b"def add(a, b):\n"+line
        if sha != digest(module):
            raise AssertionError
        return ("f"*40, module)

    def probe(self, module):
        return receipt(["5" if b"a + b" in module else "2", "1"])


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "run"
        self.parent = receipt(["-1", "1"])
        for helper in (
            patch.object(a.search_v3, "precompute", return_value=dict(elapsed_ms=0)),
            patch.object(a.search_v3, "replay", return_value=function_search.search(
                SMALL.files, SMALL.revision, SMALL.issue, k=3, hybrid=True)),
            patch.object(a.evidence_read, "read", side_effect=evidence)
        ):
            helper.start()
            self.addCleanup(helper.stop)

    def collect(self, *edits, diagnose=IDEA):
        with patch.object(a.receipt_v2, "generate", simulated(PICK, EDIT, diagnose)), \
                patch.object(a.edit_turn, "generate", simulated(*edits)):
            return asyncio.run(a.run(Fake(), None, self.parent, PIN, self.folder))

    def test_executed_feedback_fresh_parent_and_recovery(self):
        row = self.collect(WRONG, CORRECT)
        stages = [e["stage"] for e in row["events"]]
        self.assertEqual(stages, ["pick", "read", "inspect", "edit", "probe", "rethink", "correct", "probe"])
        result, patches = a.replay("Mock", SMALL, self.parent, PIN, row, set())
        self.assertIn(b"-    return a - b", patches[1])
        self.assertEqual([v["status"] for v in result["attempts"]], ["public_failed", "proposed"])
        flow = a.plan("Mock", SMALL, row["index"], self.parent, PIN)
        next(flow)
        for e in row["events"][:5]:
            step = flow.send(e)
        thought = json.loads(step["goal"])
        self.assertEqual(thought["failure"]["candidate_observations"][0]["actual"], "2")
        self.assertIn("wrong_behavior", thought["failure"]["category"])
        self.assertNotIn("collection_sha256", step["goal"])
        self.assertNotIn("candidate_sha256", step["goal"])
        correction = json.loads(flow.send(row["events"][5])["goal"])
        self.assertEqual(correction["alternative"], IDEA["alternative"])
        with self.assertRaises(FileExistsError):
            self.collect(WRONG)

    def test_no_execution_claim_on_rejected_edit(self):
        row = self.collect(dict(WRONG, start="8"), CORRECT)
        self.assertEqual(sum(e["stage"] == "probe" for e in row["events"]), 1)
        flow = a.plan("Mock", SMALL, {}, self.parent, PIN)
        next(flow)
        for e in row["events"][:4]:
            step = flow.send(e)
        feedback = json.loads(step["goal"])["failure"]
        self.assertFalse(feedback["executed"])
        self.assertEqual(feedback["candidate_observations"], [])
        self.assertEqual(row["proposal"]["attempts"][-1]["status"], "proposed")

    def test_success_stops_and_does_not_credit_two_patches(self):
        row = self.collect(CORRECT)
        self.assertEqual(len(row["proposal"]["attempts"]), 1)
        self.assertEqual(row["events"][-1]["stage"], "probe")
        self.assertEqual(row["events"][-1]["public"]["matched"], 2)

    def test_duplicate_is_not_executed(self):
        row = self.collect(WRONG, dict(WRONG, replacement="return (a)"))
        self.assertIn(row["proposal"]["attempts"][-1]["reason"], ("duplicate_edit", "duplicate_ast"))
        self.assertEqual(sum(e["stage"] == "probe" for e in row["events"]), 1)

    def test_no_retry_after_unconfirmed_run(self):
        with patch.object(Fake, "probe", side_effect=ValueError("not confirmed")):
            row = self.collect(CORRECT)
        self.assertEqual(row["proposal"]["attempts"][0]["status"], "unknown")
        self.assertEqual(len(row["proposal"]["attempts"]), 1)

    def test_tamper_with_observations_or_authorization_is_rejected(self):
        row = self.collect(WRONG, CORRECT)
        for key in ["grant", "input_sha256", "actual", "expected", "reused", "missing"]:
            copy = deepcopy(row)
            event = copy["events"][4]
            if key == "reused":
                copy["events"][-1]["public"]["run_id"] = event["public"]["run_id"]
            elif key == "missing":
                copy["events"].pop(4)
            elif key in ("actual", "expected"):
                event["public"]["examples"][0][key] = "99"
            else:
                event[key] = "x"
            with self.subTest(key=key), self.assertRaises(ValueError):
                a.replay("Mock", SMALL, self.parent, PIN, copy, set())

    def test_feedback_categories(self):
        for values, label in [(["-1", "1"], "no_effect"), (["5", "1"], "public_pass"),
                              (["2", "0"], "regression"), (["-2", "1"], "wrong_behavior")]:
            self.assertEqual(a.classify(self.parent, receipt(values)), label)
        self.assertEqual(a.classify(receipt(["2", "2"]), self.parent), "partial")
