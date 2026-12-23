"""Exercise both editing policies with synthetic arithmetic and in-memory model replies."""
import ast
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import eleven_agent as agent, eleven_model as model
from aetheros.history.admit_runner import fingerprint
from aetheros.history.receipt_v2 import ReceiptError
from aetheros.history.snapshot import digest
from test_path_agent import trace_for
from test_repair_v2 import SMALL, evidence
from test_repair_v4 import Fake, PIN, receipt


def answer(expr, bad_row=None, at="2"):
    result = dict(edits=[dict(at=at, new="return " + expr)])
    if bad_row is not None:
        result["bad_row"] = bad_row
    return result


def raw_reply(reply, arm="q8"):
    name, pin = model.PROFILES[arm]
    return dict(version="1.2.3", manifest=pin, elapsed_ns=42, response=dict(
        model=name, done=True, done_reason="stop", prompt_eval_count=21, eval_count=13,
        message=dict(role="assistant", content=json.dumps(reply))))


def inspect(raw, request, arm="q8"):
    return model.inspect(raw, request, "1.2.3", 1, arm)


def updated(turn, **changes):
    # Check semantic validation independently of the outer content digest.
    result = dict(turn, **changes)
    result["sha256"] = fingerprint({k: v for k, v in result.items() if k != "sha256"})
    return result


class Arithmetic(Fake):
    """Only the three known test expressions have implementations. Never evaluate generated code."""
    operations = {
        "a + b + 1 // b": lambda a, b: a + b + 1 // b,
        "a": lambda a, b: a,
        "a + b": lambda a, b: a + b,
    }

    def __init__(self):
        self.probed = []

    def probe(self, module):
        self.probed.append(digest(module))
        statement, = ast.parse(module).body[0].body
        operation = self.operations[ast.unparse(statement.value)]
        outputs = []
        for a, b in ((2, 3), (1, 0)):
            try:
                outputs.append(str(operation(a, b)))
            except ZeroDivisionError:
                outputs.append("error:ZeroDivisionError")
        return receipt(outputs)


class TwoTurns(unittest.TestCase):
    def setUp(self):
        self.parent = receipt(["-1", "1"])
        self.enterContext(patch.object(agent.evidence_read, "read", side_effect=evidence))

    def collect(self, *answers, arm="q8"):
        self.prompts = []
        self.case = Arithmetic()
        replies = iter(answers)

        async def complete(prompt):
            self.prompts.append(prompt)
            return inspect(raw_reply(next(replies), arm), prompt, arm)

        with TemporaryDirectory() as folder:
            job = Path(folder)/"job"
            row = asyncio.run(agent.run(self.case, None, trace_for(self.parent), self.parent,
                                        PIN, job, complete, arm))
            saved = json.loads((job/"row.json").read_bytes())
            self.assertEqual(row, saved)
            return saved

    def test_actual_public_regression_then_model_repair_on_original(self):
        for arm in model.PROFILES:
            with self.subTest(arm=arm), patch.object(agent.path_search, "alternatives") as alternatives:
                row = self.collect(answer("a + b + 1 // b"), answer("a + b", "2"), arm=arm)
                alternatives.assert_not_called()
                self.assertEqual([e["stage"] for e in row["events"]],
                                 ["read", "edit", "probe", "correct", "probe"])
                before, after = self.prompts
                self.assertNotIn("bad_row", before["schema"]["properties"])
                self.assertEqual(after["schema"]["properties"]["bad_row"]["enum"], ["2"])
                self.assertIn("2|    return a - b", after["context"])
                self.assertIn("lines=2", after["context"])
                self.assertNotIn("collection_sha256", after["context"])
                feedback = row["decision"]["feedback"]
                self.assertEqual(json.loads(after["context"].split("Failed attempt: ")[1]), feedback)
                self.assertEqual(feedback["reason"], "regression")
                self.assertTrue(feedback["executed"])
                self.assertEqual(feedback["actual"], ["OK", "error:ZeroDivisionError"])
                self.assertEqual(feedback["failures"], ["2"])
                self.assertEqual(feedback["regressed"], ["2"])
                attempts = row["decision"]["attempts"]
                self.assertEqual([(a["origin"], a["reason"]) for a in attempts],
                                 [("edit", "regression"), ("correct", "public_pass")])
                self.assertEqual([a["candidate_sha256"] for a in attempts], self.case.probed)
                self.assertEqual(row["decision"]["status"], "proposed")
                audited = []
                diff = agent.replay(SMALL, self.parent, PIN, row, set(),
                                    lambda req, event, data: audited.append(digest(data)))
                self.assertEqual(audited, [a["patch_sha256"] for a in attempts])
                self.assertIn(b"-    return a - b", diff)
                self.assertIn(b"+    return a + b\n", diff)
                self.assertNotIn(b"//", diff)

    def test_unexecuted_attempt_never_invents_a_failing_row(self):
        row = self.collect(answer("a", at="9"), answer("a + b"))
        feedback = row["decision"]["feedback"]
        self.assertFalse(feedback["executed"])
        self.assertNotIn("actual", feedback)
        self.assertEqual(feedback["reason"], "line_range")
        self.assertNotIn("bad_row", self.prompts[-1]["schema"]["properties"])
        self.assertEqual([x["probe"] for x in row["decision"]["attempts"]], [None, 1])

    def test_wrong_or_absent_counterexample_cannot_authorize_a_model_probe(self):
        for label in ("2", None, 1):
            with self.subTest(label=label), patch.object(agent.path_search, "alternatives", return_value=[]):
                row = self.collect(answer("a"), answer("a + b", label))
                self.assertEqual(row["decision"]["feedback"]["failures"], ["1"])
                self.assertEqual(row["decision"]["attempts"][-1]["reason"], "invalid_reply")
                self.assertEqual(len(self.case.probed), 1)
                self.assertIsNone(agent.replay(SMALL, self.parent, PIN, row, set()))

    def test_duplicate_ast_skips_probe_and_does_not_count_as_model_success(self):
        row = self.collect(answer("a"), answer("(a)", "1"))
        attempts = row["decision"]["attempts"]
        self.assertEqual(attempts[1]["reason"], "duplicate_ast")
        self.assertIsNone(attempts[1]["probe"])
        self.assertEqual(attempts[-1]["origin"], "operator")
        self.assertEqual(attempts[-1]["status"], "proposed")
        self.assertEqual(len(set(self.case.probed)), len(self.case.probed))
        self.assertEqual(len(self.case.probed), 2)

    def test_same_patch_cannot_reuse_a_different_arm_grant(self):
        left = self.collect(answer("a + b"), arm="q8")
        right = self.collect(answer("a + b"), arm="r32")
        self.assertEqual(left["decision"], right["decision"])
        self.assertEqual(len(left["events"]), 3)
        first, second = left["events"][-1], right["events"][-1]
        self.assertNotEqual(first["grant"]["action_sha256"], second["grant"]["action_sha256"])
        second["grant"] = first["grant"]
        with self.assertRaisesRegex(ValueError, "unbound probe"):
            agent.replay(SMALL, self.parent, PIN, right, set())
        with self.assertRaises(ValueError):
            agent.replay(SMALL, self.parent, "b"*64, left, set())

    def test_replay_rejects_event_or_feedback_drift(self):
        row = self.collect(answer("a"), answer("a + b", "1"))
        for field in ("arm", "prompt", "reply", "feedback", "actual", "run_id", "order", "extra", "missing"):
            bad = deepcopy(row)
            events = bad["events"]
            if field == "arm":
                bad["arm"] = "r32"
            elif field == "prompt":
                events[3]["input_sha256"] = events[1]["input_sha256"]
            elif field == "reply":
                events[1]["turn"]["response"] = "{}"
            elif field == "feedback":
                bad["decision"]["feedback"]["failures"] = ["2"]
            elif field == "actual":
                events[2]["public"]["examples"][0]["actual"] = "4"
            elif field == "run_id":
                events[4]["public"]["run_id"] = events[2]["public"]["run_id"]
            elif field == "order":
                events[1], events[3] = events[3], events[1]
            elif field == "extra":
                events.append(events[-1])
            else:
                events.pop()
            with self.subTest(field=field), self.assertRaises(ValueError):
                agent.replay(SMALL, self.parent, PIN, bad, set())


class ModelEvidence(unittest.TestCase):
    def setUp(self):
        parent = receipt(["-1", "1"])
        selection = agent.path_trace.locate(SMALL, parent, trace_for(parent))
        self.request = agent.prompt(SMALL, selection["selected"], selection, parent)
        self.raw = raw_reply(answer("a + b"))
        self.turn = inspect(self.raw, self.request)

    def test_identity_bound_at_capture_and_replay(self):
        for field in ("model", "manifest", "version", "done", "role", "tool_calls"):
            raw = deepcopy(self.raw)
            if field in {"manifest", "version"}:
                raw[field] = "foreign"
            elif field in {"model", "done"}:
                raw["response"][field] = False
            else:
                raw["response"]["message"][field] = "unexpected"
            with self.subTest(field=field), self.assertRaises(ValueError):
                inspect(raw, self.request)
        with self.assertRaises(ValueError):
            model.verify(self.request, self.turn, "r32")
        with self.assertRaises(ValueError):
            model.verify(dict(self.request, context="other request"), self.turn, "q8")
        for change in (dict(model=model.PROFILES["r32"][1]), dict(elapsed_ns=0),
                       dict(elapsed_ms=True), dict(elapsed_ns=2_000_000), dict(version="invalid")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                model.verify(self.request, updated(self.turn, **change), "q8")

    def test_counter_invariants_even_with_a_matching_content_digest(self):
        usage = self.turn["usage"]
        for invalid in (dict(total_tokens=35), dict(total_tokens=34.0), dict(prompt_tokens=True),
                        dict(completion_tokens=0, total_tokens=21),
                        dict(completion_tokens=model.LIMIT+1, total_tokens=model.LIMIT+22)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                model.verify(self.request, updated(self.turn, usage=dict(usage, **invalid)), "q8")

    def test_context_budget_is_the_current_model_budget_on_both_paths(self):
        budget = model.OPTIONS["num_ctx"]
        self.raw["response"].update(prompt_eval_count=budget-1, eval_count=1)
        valid = inspect(self.raw, self.request)
        self.assertEqual(model.verify(self.request, valid, "q8"), (answer("a + b"), None))
        self.raw["response"]["prompt_eval_count"] += 1
        with self.assertRaises((ValueError, ReceiptError)):
            inspect(self.raw, self.request)
        excessive = dict(valid["usage"], prompt_tokens=budget, total_tokens=budget+1)
        with self.assertRaises(ValueError):
            model.verify(self.request, updated(valid, usage=excessive), "q8")

    def test_cut_off_output_is_never_recovered_as_a_valid_edit(self):
        self.raw["response"]["done_reason"] = "length"
        receipt = inspect(self.raw, self.request)
        self.assertEqual(model.verify(self.request, receipt, "q8"), (None, "output_truncated"))
