"""Offline adaptive trajectories. No model, execution backend or repository is used."""

import asyncio
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import adaptive, followup, function_search, repair_v4 as v4
from aetheros.history.pair_agent import View
from aetheros.history.snapshot import digest
from test_repair_v2 import EDIT, PICK, SMALL, evidence, simulated
from test_repair_v4 import CORRECT, IDEA, PIN, WRONG, Fake, receipt


NUMBERED = dict(IDEA, witness="1")
TRUTHY = dict(WRONG, replacement="return value or default")
REVIEW = dict(witness="0,8", failed_assumption="Zero was treated as missing.",
              alternative="Use the default only for None.")
REPLACE = dict(replacement="return default if value is None else value")


def values(first, second):
    record = receipt(["5", "1"])
    rows = [dict(input=x, expected=y, actual=z, passed=y == z) for x, y, z in
            (("None,7", "7", first), ("0,8", "0", second))]
    return dict(record, examples=rows, matched=sum(r["passed"] for r in rows),
                observed_sha256=v4.fingerprint(rows))


class Defaults(Fake):
    source = b"def prefer(value, default):\n    return value\n"

    def inputs(self, repo):
        return View({"src/default.py": self.source}, SMALL.revision,
                    "Only None is missing. Preserve integer values.", "src/default.py")

    def apply(self, repo, diff, sha):
        line, = [s[1:] for s in diff.splitlines(True) if s.startswith(b"+    return")]
        module = self.source.splitlines(True)[0] + line
        if digest(module) != sha or b"-    return value\n" not in diff:
            raise AssertionError("not a fresh edit of the original")
        return sha[:40], module

    def probe(self, module):
        expected = {TRUTHY["replacement"]: ("7", "8"), REPLACE["replacement"]: ("7", "0")}
        return values(*expected[module.decode().splitlines()[1].strip()])


class Wrapper(Fake):
    source = (b"def project(model, size):\n    return model.transform(width=size)\n\n"
              b"def resize(model, size):\n    return project(model, size)\n")

    def inputs(self, repo):
        return View({"src/image.py": self.source}, SMALL.revision,
                    "The resize wrapper should resize both dimensions.", "src/image.py")

    def apply(self, repo, diff, sha):
        module = self.source.replace(b"width=size", b"height=size, width=size")
        if digest(module) != sha or b"+    return model.transform(height=size, width=size)" not in diff:
            raise AssertionError("unexpected delegated edit")
        return sha[:40], module

    def probe(self, module):
        return receipt(["5", "1"])


class AdaptiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.parent = receipt(["-1", "1"])
        self.case = Fake()
        self.encode = self.enterContext(patch.object(v4.search_v3, "precompute",
                                                     return_value=dict(elapsed_ms=0)))
        self.read = self.enterContext(patch.object(v4.evidence_read, "read", side_effect=evidence))

        def hits(task, index, *, k):
            return function_search.search(task.files, task.revision, task.issue, k=k)

        self.enterContext(patch.object(v4.search_v3, "replay", side_effect=hits))
        self.enterContext(redirect_stdout(StringIO()))

    def collect(self, *edits, idea=NUMBERED, prefix=None, frozen=False):
        path = self.root / str(len(list(self.root.iterdir())))
        messages = [idea] if prefix else [PICK, EDIT, idea]
        with patch.object(v4.receipt_v2, "generate", simulated(*messages)), \
                patch.object(v4.edit_turn, "generate", simulated(*edits)):
            args = self.case, None, self.parent, PIN, path
            if frozen:
                return asyncio.run(v4.run(*args))
            return asyncio.run(adaptive.run(*args, prefix=prefix))

    def replay(self, row):
        return adaptive.replay(self.case.key, self.case.inputs(None), self.parent, PIN, row, set())

    def prompts(self, row):
        flow = adaptive.plan(self.case.key, self.case.inputs(None), row["index"], self.parent, PIN)
        step = next(flow)
        result = {}
        for event in row["events"]:
            request, _ = v4.unpack(step)
            self.assertEqual(request["stage"], event["stage"])
            if "goal" in request:
                result[request["stage"]] = json.loads(request["goal"])
            try:
                step = flow.send(event)
            except StopIteration:
                self.assertIs(event, row["events"][-1])
                return result
        self.fail("trajectory did not terminate")

    def test_public_failure_bound_to_numbered_witness_and_clean_correction(self):
        row = self.collect(WRONG, CORRECT)
        self.assertEqual([e["stage"] for e in row["events"]],
                         ["pick", "read", "inspect", "edit", "probe", "rethink", "correct", "probe"])
        proposal, patches = self.replay(row)
        self.assertEqual(proposal, row["proposal"])
        self.assertEqual(proposal["route"], "counterexample")
        self.assertEqual([a["status"] for a in proposal["attempts"]], ["public_failed", "proposed"])
        self.assertEqual(len(patches), 2)
        for diff in patches:
            self.assertIn(b"-    return a - b", diff)
        prompts = self.prompts(row)
        review, correction = prompts["rethink"], prompts["correct"]
        self.assertTrue(review["failure"]["executed"])
        self.assertEqual(review["candidate"][0], dict(number="1", input="2,3", expected="5", actual="2"))
        self.assertEqual(correction["failed_case"], review["candidate"][0])
        self.assertEqual(correction["discard"], IDEA["failed_assumption"])
        self.assertEqual(correction["alternative"], IDEA["alternative"])
        for hidden in ("candidate_sha256", "collection_sha256", "backend_digest", "run_id"):
            self.assertNotIn(hidden, json.dumps(prompts))
        followup.check_reuse(row, None)

    def test_passed_or_malformed_number_is_not_a_witness(self):
        for witness in ("2", "3", "0", "01", "-1", "1.0", "1 extra", ""):
            with self.subTest(witness=witness):
                row = self.collect(WRONG, idea=dict(NUMBERED, witness=witness))
                proposal, patches = self.replay(row)
                last = proposal["attempts"][-1]
                self.assertEqual(last["status"], "invalid")
                self.assertEqual(last["reason"], "unbound_counterexample" if witness else "empty_reflection")
                self.assertIsNone(patches[-1])
                self.assertEqual(row["events"][-1]["stage"], "rethink")

    def test_structural_rejection_never_invents_execution(self):
        row = self.collect(dict(WRONG, start="9", end="9"), CORRECT, idea=IDEA)
        self.assertEqual(row["proposal"]["route"], "structural")
        self.assertEqual(sum(e["stage"] == "probe" for e in row["events"]), 1)
        review = self.prompts(row)["rethink"]
        self.assertFalse(review["failure"]["executed"])
        self.assertNotIn("candidate", review)
        self.assertNotIn("witness", review["reply"])
        self.assertEqual(self.replay(row)[0]["attempts"][-1]["reason"], "public_pass")

    def test_equivalent_retry_is_never_executed(self):
        row = self.collect(WRONG, dict(WRONG, replacement="return (a)"))
        self.assertEqual(self.replay(row)[0]["attempts"][-1]["reason"], "duplicate_edit")
        self.assertEqual(sum(e["stage"] == "probe" for e in row["events"]), 1)

    def test_truthiness_route_binds_regression_and_only_accepts_a_statement(self):
        self.case, self.parent = Defaults(), values("null", "0")
        row = self.collect(TRUTHY, REPLACE, idea=REVIEW)
        proposal, patches = self.replay(row)
        self.assertEqual([a["reason"] for a in proposal["attempts"]], ["regression", "public_pass"])
        self.assertIn(REPLACE["replacement"].encode(), patches[-1])
        review = self.prompts(row)["rethink"]
        self.assertEqual(review["failing"], dict(input="0,8", actual="8", expected="0"))
        self.assertEqual(review["passing"], [dict(input="None,7", actual="7", expected="7")])
        correction = self.prompts(row)["correct"]
        self.assertEqual(correction["reply"], dict(replacement=None))
        self.assertEqual(correction["line"], "2")
        self.assertEqual(correction["rule"], REVIEW["alternative"])
        for replacement, reason in (("return (value or default)", "duplicate_ast"),
                                    ("return value\nreturn default", "not_one_statement"),
                                    ("value = default", "statement_changed"),
                                    ("return +", "invalid_statement")):
            with self.subTest(replacement=replacement):
                bad = self.collect(TRUTHY, dict(replacement=replacement), idea=REVIEW)
                self.assertEqual(self.replay(bad)[0]["attempts"][-1]["reason"], reason)
                self.assertEqual(sum(e["stage"] == "probe" for e in bad["events"]), 1)

    def test_truthiness_witness_must_reference_the_regression(self):
        self.case, self.parent = Defaults(), values("null", "0")
        for witness in ("None,7", "0,80", "2", ""):
            with self.subTest(witness=witness):
                row = self.collect(TRUTHY, idea=dict(REVIEW, witness=witness))
                self.assertEqual(self.replay(row)[0]["attempts"][-1]["reason"], "unbound_counterexample")
                self.assertEqual(row["events"][-1]["stage"], "rethink")

    def test_body_rejection_can_follow_a_single_verified_delegate(self):
        self.case = Wrapper()
        crossed = dict(WRONG, start="4", end="4")
        revision = dict(line="2", keyword="height", value="size",
                        failed_assumption="The wrapper already passed the size.")
        row = self.collect(crossed, revision)
        self.assertEqual([e["stage"] for e in row["events"]],
                         ["pick", "read", "inspect", "edit", "read", "correct", "probe"])
        proposal, patches = self.replay(row)
        self.assertEqual(proposal["route"], "delegate")
        self.assertEqual(proposal["selected"]["symbol"], "project")
        self.assertEqual(proposal["reads"], [1, 2])
        self.assertEqual([a["reason"] for a in proposal["attempts"]], ["body_only", "public_pass"])
        self.assertIsNone(patches[0])
        self.assertIn(b"height=size, width=size", patches[1])
        invalid = self.collect(crossed, dict(revision, value="model"))
        self.assertEqual(self.replay(invalid)[0]["attempts"][-1]["reason"], "ambiguous_call")
        self.assertNotIn("probe", [e["stage"] for e in invalid["events"]])

    def test_success_or_unconfirmed_probe_always_stops(self):
        row = self.collect(CORRECT)
        self.assertEqual(self.replay(row)[0]["attempts"][0]["status"], "proposed")
        with patch.object(self.case, "probe", side_effect=ValueError("unconfirmed")):
            unknown = self.collect(WRONG)
        proposal, _ = self.replay(unknown)
        self.assertEqual(len(proposal["attempts"]), 1)
        self.assertEqual(proposal["attempts"][0]["reason"], "unconfirmed_probe")
        for record in (row, unknown):
            self.assertEqual(record["events"][-1]["stage"], "probe")
            self.assertEqual(record["proposal"]["route"], "direct")

    def test_reuse_only_frozen_first_edit_then_run_new_public_checks(self):
        old = self.collect(WRONG, CORRECT, frozen=True, idea=IDEA)
        self.read.reset_mock()
        self.encode.reset_mock()
        row = self.collect(CORRECT, prefix=old)
        self.read.assert_not_called()
        self.encode.assert_not_called()
        self.assertEqual(row["reused"], 4)
        self.assertEqual(row["events"][:4], old["events"][:4])
        self.assertNotEqual(row["events"][4]["public"]["run_id"], old["events"][4]["public"]["run_id"])
        followup.check_reuse(row, old)
        self.assertEqual(self.replay(row)[0]["attempts"][-1]["status"], "proposed")
        for key in ("count", "index", "prefix", "missing", "unexpected"):
            bad = deepcopy(row)
            if key == "count":
                bad["reused"] += 1
            elif key == "index":
                bad["index"]["elapsed_ms"] += 1
            elif key == "prefix":
                bad["events"][3]["turn"]["response"] = json.dumps(CORRECT)
            elif key == "missing":
                del bad["events"][1]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "archive mismatch"):
                followup.check_reuse(bad, None if key == "unexpected" else old)
        altered = deepcopy(old)
        altered["events"][0]["input_sha256"] = "0"*64
        with self.assertRaises(ValueError):
            self.collect(prefix=altered)

    def test_replay_rejects_changed_feedback_grant_or_event_count(self):
        row = self.collect(WRONG, CORRECT)
        for key in ("prompt", "grant", "actual", "reuse", "missing", "extra"):
            bad = deepcopy(row)
            events = bad["events"]
            if key == "prompt":
                events[5]["input_sha256"] = "0"*64
            elif key == "grant":
                events[4]["grant"]["status"] = "rejected"
            elif key == "actual":
                events[4]["public"]["examples"][0]["actual"] = "3"
            elif key == "reuse":
                events[-1]["public"]["run_id"] = events[4]["public"]["run_id"]
            elif key == "missing":
                events.pop()
            else:
                events.append(events[-1])
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.replay(bad)
