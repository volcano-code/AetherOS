"""Offline malformed-answer controls with a synthetic local read peer."""

from contextlib import ExitStack, nullcontext
from copy import deepcopy
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aetheros.history import locator, pair_rejection as rejection
from aetheros.history.pair_agent import View
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest
from aetheros.ledger.models import canonical_json
from aetheros.retrieval.protocol import invoke

TASK = View({"src/day.py": b"def refund(days): return days < 7\n",
             "src/item.py": b"def quote(): return 3\n",
             "src/other.py": b"def total(): return 4\n"},
            "a" * 40, "Refund should count partial days.", "src/day.py")
SEARCH = dict(action="search", query="refund")
READ = dict(action="read", rank="1")


def turn(goal_hash, answer, number):
    response = answer if isinstance(answer, str) else canonical_json(answer)
    return dict(response=response, prompt_sha256=goal_hash,
                metrics=dict(usage=dict(prompt_tokens=12, completion_tokens=2, total_tokens=14),
                             local_inference=dict(response_sha256=digest(response.encode())),
                             provider_ms=1, live_attempts=0, provider_attempts=1, usage_source="ollama"),
                runtime=dict(requests=1, termination_confirmed=True, cleanup_confirmed=True,
                             session_sha256=str(number) * 64))


class RejectionTests(unittest.TestCase):
    def raw(self, *answers):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        state = path / "autonomous"
        state.mkdir()
        refs = TASK.index()
        peer = SimpleNamespace(cancel=Event(), image_id=locator.MCP_IMAGE,
                               call=lambda name, args: invoke(refs.index, name, args))
        with ExitStack() as stack, patch("scripts.ci.retrieval_transport.connect",
                                         return_value=nullcontext(peer)):
            plan = locator._plan(refs, TASK.issue, locator._live(stack, refs, state))
            goal, _ = next(plan)
            for i, answer in enumerate(answers, 1):
                marker = digest(goal.encode())
                (state / f"turn-{i}.started").write_bytes(marker.encode())
                step = turn(marker, answer, i)
                save(state / f"turn-{i}.json", step)
                if i != len(answers):
                    goal, _ = plan.send(step)
        return path

    def test_bad_rank_and_bad_decision_are_counted_once(self):
        for replies in ((SEARCH, dict(READ, rank="2")),
                        (SEARCH, READ, dict(action="select", reason=""))):
            path = self.raw(*replies)
            trace = rejection.from_disk(TASK, path, 100)
            receipt = rejection.reconstruct(TASK, trace)
            self.assertEqual((receipt["status"], receipt["located"]), ("invalid", False))
            self.assertEqual(receipt["usage"]["total_tokens"], 14 * len(replies))
            self.assertEqual(receipt["calls"], len(replies))
            self.assertEqual(receipt["evidence_bytes"] > 0, len(replies) == 3)
            save(path / "trace.json", trace)
            save(path / "proposal.json", receipt)
            self.assertEqual(rejection.from_disk(TASK, path, 100), trace)
            with self.assertRaises(ValueError):
                rejection.from_disk(TASK, path, 101)

    def test_rejected_first_response_has_no_ledger(self):
        for answer in ("not JSON", {"result": "no"}, dict(SEARCH, query="../file.py")):
            trace = rejection.from_disk(TASK, self.raw(answer), 25)
            self.assertIsNone(trace["ledger_sha256"])
            self.assertEqual(rejection.reconstruct(TASK, trace)["calls"], 1)

    def test_valid_or_interrupted_locator_cannot_be_converted_to_invalid(self):
        for replies in ((SEARCH,), (dict(action="stop", query=""),), (SEARCH, READ),
                        (SEARCH, READ, dict(action="select", reason="The comparison is wrong."))):
            with self.assertRaises(ValueError):
                rejection.from_disk(TASK, self.raw(*replies), 100)

    def test_missing_settlement_and_mcp_errors_do_not_count_as_model_errors(self):
        path = self.raw(SEARCH, dict(READ, rank="7"))
        with patch.object(rejection, "invoke", side_effect=ValueError("MCP unavailable")):
            with self.assertRaises(ValueError):
                rejection.from_disk(TASK, path, 100)
        db = sqlite3.connect(path / "autonomous" / "reads.sqlite")
        db.execute("DELETE FROM ledger_events WHERE sequence=4")
        db.commit()
        db.close()
        with self.assertRaises(ValueError):
            rejection.from_disk(TASK, path, 100)

    def test_refuse_extra_calls_edits_or_altered_files(self):
        for name in ("edit.started", "fix.patch", "autonomous/turn-2.started",
                     "autonomous/turn-1.started", "autonomous/turn-1.json"):
            path = self.raw("bad")
            with (path / name).open("ab") as f:
                f.write(b" ")
            with self.subTest(name=name), self.assertRaises(ValueError):
                rejection.from_disk(TASK, path, 100)
        path = self.raw("bad")
        raw = path / "autonomous" / "turn-1.json"
        other = self.raw("bad") / "autonomous" / "turn-1.json"
        raw.unlink()
        raw.symlink_to(other)
        with self.assertRaises(ValueError):
            rejection.from_disk(TASK, path, 100)

    def test_public_replay_must_reproduce_model_mistake(self):
        trace = rejection.from_disk(TASK, self.raw(SEARCH, dict(READ, rank="4")), 100)
        for update in (lambda t: t["turns"][0]["runtime"].update(cleanup_confirmed=False),
                       lambda t: t["turns"][-1]["metrics"].update(live_attempts=1),
                       lambda t: t["turns"][-1].update(prompt_sha256="a"*64),
                       lambda t: t["turns"].append(t["turns"][0]),
                       lambda t: t.update(elapsed_ms=0)):
            broken = deepcopy(trace)
            update(broken)
            with self.assertRaises(ValueError):
                rejection.reconstruct(TASK, broken)
