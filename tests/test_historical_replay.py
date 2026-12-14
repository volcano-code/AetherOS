"""No OSS checkout, daemon or model required by the release gate."""

from contextlib import contextmanager
import json
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import contract, proposal, workflow
from aetheros.history.snapshot import TARGET, digest
from aetheros.history.verify import _validate
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.ledger.store import ConcurrentAppendError, SQLiteEventStore

ISSUE = {"problem": "The get_file_info time values have wrong units."}
REQUEST = dict(ISSUE, acceptance="modified and created must be integer milliseconds, truncated.")
# Stand-in for the two editable values. No upstream source or model needed.
BASE = ("\n" * 26 + 'record = {"created": os.path.getctime(path), "modified": os.path.getmtime(path)}\n'
        + "\n" * 6 + "UNRELATED = 1\n").encode()
ANSWER = canonical_json(dict(modified="round(os.path.getmtime(path))",
                             created="int(os.path.getctime(path))"))


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(SQLiteEventStore())
        self.replay = workflow.Replay(self.store)
        self.enterContext(patch.object(proposal, "SOURCE_SHA", digest(BASE)))

    def test_clarification_binds_previous_and_preserves_history(self):
        self.replay.submit(ISSUE)
        first = self.replay.head
        self.assertEqual(self.replay.stage, "clarify")
        self.assertIsNone(self.replay.next_action())
        with self.assertRaises(ValueError):
            self.replay.submit(REQUEST)
        self.replay.submit(REQUEST, first)
        self.assertNotEqual(first, self.replay.head)
        self.assertEqual(self.replay.status()["details"]["version"], 2)
        self.assertEqual(workflow.Replay(self.store).stage, "ready")
        with self.assertRaises(ValueError):
            self.replay.advance("reproduce", first, Path())

    def test_missing_fields_and_foreign_targets(self):
        for key in ("modified", "created", "integer", "milliseconds", "truncated"):
            _, questions = workflow.intake(dict(ISSUE, acceptance=REQUEST["acceptance"].replace(key, "")))
            self.assertTrue(questions)
        for key in ("path", "repo", "command", "patch", "image", "tests", "revision"):
            with self.assertRaises(ValueError):
                workflow.intake(dict(REQUEST, **{key: "ignored"}))
        with self.assertRaises(ValueError):
            parse_protocol_json(b'{"problem":"a","problem":"b"}')

    def test_subject_or_conflicting_condition_requires_clarification(self):
        for item in (dict(REQUEST, problem="get_file_info"),
                     dict(REQUEST, acceptance="not " + REQUEST["acceptance"])):
            self.assertTrue(workflow.intake(item)[1])

    def test_invalid_baseline_blocks_proposal(self):
        self.replay.submit(REQUEST)
        with patch.object(workflow, "checkout"):
            with patch.object(workflow, "run_suite", side_effect=ValueError("invalid evidence")):
                with self.assertRaises(ValueError):
                    self.replay.advance("reproduce", self.replay.head, Path())
        self.assertEqual(self.replay.stage, "failed")
        self.assertIsNone(self.replay.next_action())

    def test_checkout_denied_after_rejection_or_stale_decision(self):
        self.replay.submit(REQUEST)
        stale = workflow.Replay(self.store)
        self.replay.advance("reproduce", self.replay.head, Path(), reject=True)
        with patch.object(workflow, "checkout") as checkout:
            with self.assertRaises(ConcurrentAppendError):
                stale.advance("reproduce", stale.head, Path())
            with self.assertRaises(ValueError):
                self.replay.advance("reproduce", self.replay.head, Path())
            checkout.assert_not_called()

    def test_policy_change_or_skipped_baseline_stops(self):
        self.replay.submit(REQUEST)
        with self.assertRaises(ValueError):
            self.replay.advance("propose", self.replay.head, Path())
        with patch.object(workflow, "TEST_IMAGE", "other"), self.assertRaises(ValueError):
            self.replay.advance("reproduce", self.replay.head, Path())

    def test_incomplete_dispatch_is_spent(self):
        self.replay.submit(REQUEST)
        with patch.object(self.replay, "_run", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.replay.advance("reproduce", self.replay.head, Path())
        self.assertIsNone(workflow.Replay(self.store).next_action())

    def test_model_context_is_only_issue_and_function(self):
        goal = json.loads(proposal.goal_for(dict(REQUEST, extra="ignored"), BASE))
        self.assertEqual(set(goal), {"function", "problem", "acceptance", "reply"})
        self.assertNotIn("UNRELATED", goal["function"])
        self.assertEqual(goal["reply"], dict(modified=None, created=None))
        with self.assertRaises(ValueError):
            proposal.goal_for(REQUEST, BASE + b"\n")

    def test_expression_boundaries(self):
        candidate, diff = proposal.render(BASE, ANSWER)
        self.assertIn(b"round(os.path.getmtime(path))", candidate)
        self.assertTrue(diff.startswith(b"--- a/app/user_manager.py\n"))
        for value in ["foo()", "path", "2 ** 999", "3 # comment", "4\n", "(", "x.y", None]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                proposal.render(BASE, canonical_json(dict(json.loads(ANSWER), created=value)))
        for value in [proposal.FIELDS, dict(json.loads(ANSWER), path="a"), []]:
            with self.assertRaises(ValueError):
                proposal.render(BASE, canonical_json(value))

    def test_original_requires_exact_observations(self):
        values = contract.expected("regression", True)
        stdout = canonical_json(values) + "\n"
        self.assertEqual(contract.assess(stdout, "regression", True)["matched"], 0)
        for invalid in (stdout + "extra", "[]\n", "{}", "null", "OK", stdout.replace("nested", "other")):
            with self.assertRaises(ValueError):
                contract.assess(invalid, "regression", True)

    def test_type_and_clock_identity_are_scored(self):
        values = contract.expected("independent", False)
        values[0]["modified"] = 0.0
        values[1]["created"] = values[1]["modified"]
        grade = contract.assess(canonical_json(values) + "\n", "independent", False)
        self.assertEqual(grade["matched"], 3)

    def test_frozen_delivery_with_and_without_git_retry(self):
        for retry in (False, True):
            with self.subTest(retry=retry), SQLiteEventStore() as store, TemporaryDirectory() as temp:
                self._delivery(workflow.Replay(store), Path(temp), retry)

    def _delivery(self, replay, root, retry):
        metrics = dict(local_inference=dict(response_sha256=digest(ANSWER.encode())),
                       provider_attempts=1, live_attempts=0, usage_source="ollama",
                       usage=dict(prompt_tokens=2, completion_tokens=1, total_tokens=3))
        turn = dict(response=ANSWER, metrics=metrics,
                    prompt_sha256=digest(proposal.goal_for(REQUEST, BASE).encode()),
                    runtime=dict(requests=1, termination_confirmed=True, cleanup_confirmed=True))
        (root / "app").mkdir()
        (root / "LICENSE").touch()
        applied = []

        @contextmanager
        def checkout(repo, diff=None):
            if diff:
                applied.append(diff)
                if retry and len(applied) == 1:
                    raise CalledProcessError(1, "git")
            (root / TARGET).write_bytes(proposal.render(BASE, ANSWER)[0] if diff else BASE)
            yield root

        def decide(action):
            replay.advance(action, replay.head, root, root / "output")

        replay.submit(ISSUE)
        replay.submit(REQUEST, replay.head)
        with (patch.object(workflow, "checkout", checkout),
              patch.object(workflow, "generate", return_value=turn) as generate,
              patch.object(workflow, "run_suite", return_value=dict(matched=1, total=1))):
            decide("reproduce")
            decide("propose")
            if retry:
                with self.assertRaises(CalledProcessError):
                    decide("apply")
            decide("apply")
            decide("test")
            decide("export")
            generate.assert_awaited_once()
        report = json.loads((root / "output/report.json").read_bytes())
        _, diff, _, _ = _validate(report, BASE)
        self.assertEqual(set(applied), {diff})
        self.assertEqual((root / "output/fix.patch").read_bytes(), diff)
        report["events"][-1]["payload"]["reviewed"] = "0" * 64
        with self.assertRaises(ValueError):
            _validate(report, BASE)
