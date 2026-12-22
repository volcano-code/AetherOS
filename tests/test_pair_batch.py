"""Synthetic responses exercise generation and the freeze boundary with zero model I/O."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from itertools import count
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import pair_agent as agent, pair_batch as batch
from aetheros.history import pair_protocol as policy, pair_score
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest
from aetheros.ledger.models import canonical_json

TARGET = "src/example/pay.py"
FILES = {TARGET: b"def refund(amount):\n    return amount - 1\n",
         "src/example/tag.py": b"def tag(key): return key\n",
         "src/example/title.py": b"def title(label): return label\n"}
TASK = agent.View(FILES, "a"*40, "Refund subtracts one from the amount.", TARGET)
PLAN = {"synthetic": True}


def synthetic_turn(goal, answer):
    message = canonical_json(answer)
    return dict(response=message, prompt_sha256=digest(goal.encode()),
                metrics=dict(usage=dict(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                             local_inference=dict(response_sha256=digest(message.encode())),
                             provider_ms=0, live_attempts=0, provider_attempts=1, usage_source="ollama"),
                runtime=dict(requests=1, termination_confirmed=True, cleanup_confirmed=True,
                             session_sha256=digest(uuid4().bytes)))


async def generate_turn(goal, *, system):
    if system == agent.FIXED_SYSTEM:
        answer = dict(action="select", rank="1", reason="refund directly subtracts one")
    elif system == agent.pair_edit.EDIT_SYSTEM:
        answer = dict(action="edit", before="amount - 1", replacement="amount")
    elif system == agent.locator.QUERY:
        answer = dict(action="stop", query="")
    else:
        raise AssertionError("unexpected tool")
    return synthetic_turn(goal, answer)


class PairBatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.folder = self.root / "batch"
        self.output = self.root / "results"
        self.view = self.enterContext(patch.object(agent, "view", return_value=TASK))
        self.enterContext(patch.object(agent, "monotonic_ns", side_effect=count(0, 1_000_000)))
        self.turns = self.enterContext(patch.object(agent.proposal, "generate", side_effect=generate_turn))
        self.grade = self.enterContext(patch.object(batch.pair_judge, "grade",
                                                   side_effect=AssertionError("no Docker")))

    def generate(self, pilot=True):
        return asyncio.run(batch.generate(self.root, self.folder, PLAN, pilot))

    def judge(self, approved, pilot=True, output=None, closing=False):
        return batch.judge(self.root, self.folder, approved, PLAN, pilot,
                           output or self.output, closing=closing)

    def test_all_ten_positions_are_frozen_before_any_grade(self):
        approved = self.generate(False)
        frozen = policy.load_checked(self.folder / "frozen.json", approved)
        patches = batch.validate(self.root, frozen, approved, PLAN, False, self.folder)
        self.assertEqual([r["slot"] for r in frozen["results"]], pair_score.schedule())
        self.assertEqual([p is not None for p in patches],
                         [s["arm"] == "A" for s in pair_score.schedule()])
        self.assertEqual(self.turns.await_count, 15)
        self.grade.assert_not_called()
        with self.assertRaises(FileExistsError):
            self.generate(False)

    def test_digest_permissions_receipts_and_extra_attempts(self):
        approved = self.generate()
        with self.assertRaisesRegex(ValueError, "artifact"):
            self.judge("0"*64)
        extra = self.folder / "P0-B/autonomous/turn-2.started"
        extra.write_text("0"*64)
        with self.assertRaisesRegex(ValueError, "attempts"):
            self.judge(approved)
        extra.unlink()
        changed = self.folder / "P0-A/fix.patch"
        changed.write_bytes(changed.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError, "altered"):
            self.judge(approved)
        self.grade.assert_not_called()

    def test_wrong_target_and_stop_cannot_get_edits(self):
        self.view.return_value = replace(TASK, target="src/example/tag.py")
        approved = self.generate()
        result = self.judge(approved)
        self.assertEqual([r["status"] for r in result["rows"]], ["off_scope", "stopped"])
        self.assertEqual(self.turns.await_count, 2)
        self.grade.assert_not_called()

    def test_rejected_mcp_answer_is_a_terminal_observation(self):
        async def malformed(goal, *, system):
            if system == agent.locator.QUERY:
                return synthetic_turn(goal, {"action": "search", "query": "../src/example"})
            return synthetic_turn(goal, {"action": "stop", "rank": "0", "reason": "no match"})

        self.turns.side_effect = malformed
        approved = self.generate(False)
        result = self.judge(approved, False)
        self.assertEqual(result["summary"]["arms"]["B"]["statuses"], {"invalid": 5})
        self.assertEqual(result["summary"]["arms"]["A"]["statuses"], {"stopped": 5})
        self.assertEqual(result["summary"]["arms"]["B"]["calls"], 5)
        self.grade.assert_not_called()

    def test_no_candidate_has_edit_authority_on_its_own(self):
        approved = self.generate()
        frozen = policy.load_checked(self.folder / "frozen.json", approved)
        row = frozen["results"][0]
        original = batch.approval(row, approved)
        self.assertNotEqual(batch.approval(row, "b"*64), original)
        row["proposal"]["patch_sha256"] = "c"*64
        self.assertNotEqual(batch.approval(row, approved), original)
        with self.assertRaisesRegex(ValueError, "observation"):
            batch.validate(self.root, frozen, digest(batch._encoded(frozen)), PLAN, True)
        self.grade.assert_not_called()

    def test_reconstruct_rejects_extra_turn_wrong_rank_or_changed_issue(self):
        approved = self.generate()
        frozen = policy.load_checked(self.folder / "frozen.json", approved)
        a, b = [r["trace"] for r in frozen["results"]]
        with self.assertRaises(ValueError):
            agent.reconstruct(TASK, "B", dict(b, editor=a["editor"]))
        with self.assertRaises(ValueError):
            agent.reconstruct(replace(TASK, issue="Different."), "A", a)
        for obj in [dict(a, elapsed_ms=agent.SECONDS*1000+1), dict(a, extra="yes")]:
            with self.assertRaises(ValueError):
                agent.reconstruct(TASK, "A", obj)
        wrong = deepcopy(a)
        wrong["location"]["response"] = '{"action":"select","rank":"2","reason":"bad"}'
        with self.assertRaises(ValueError):
            agent.reconstruct(TASK, "A", wrong)

    def test_seal_interruption_keeps_denominator_and_nulls(self):
        self.turns.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.generate(False)
        self.assertFalse((self.folder / "frozen.json").exists())
        approved = batch.seal_interrupted(self.folder, PLAN, False)
        report = self.judge(approved, False)
        self.assertEqual([r["status"] for r in report["rows"]], ["unknown"] + ["missing"] * 9)
        self.assertEqual(report["summary"]["fixed_grid"]["neither"], 5)
        self.assertIsNone(report["summary"]["arms"]["A"]["tokens"])
        with self.assertRaises(ValueError):
            batch.seal_interrupted(self.folder, PLAN, False)
        self.turns.assert_awaited_once()
        self.grade.assert_not_called()

    def test_interrupted_grading_can_only_be_closed_without_redispatch(self):
        approved = self.generate(False)
        self.grade.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.judge(approved, False)
        with self.assertRaises(ValueError):
            self.judge(approved, False, self.root / "another")
        closed = self.judge(approved, False, closing=True)
        self.assertEqual(closed["summary"]["arms"]["A"]["statuses"], {"unknown": 5})
        self.assertEqual(closed["summary"]["arms"]["B"]["statuses"], {"stopped": 5})
        self.assertEqual(closed["summary"]["arms"]["A"]["tokens"], 150)
        with self.assertRaises(ValueError):
            self.judge(approved, False, closing=True)
        self.grade.assert_called_once()

    def test_resigned_protocol_cannot_change_prompt_order_or_budget(self):
        plan = policy.protocol()
        for i, mutate in enumerate((lambda d: d["schedule"].reverse(),
                                    lambda d: d["limits"].update(retries=1),
                                    lambda d: d["prompts"].update(edit="choose another path"),
                                    lambda d: d["tasks"].pop(),
                                    lambda d: d["source_sha256"].clear())):
            candidate = deepcopy(plan)
            mutate(candidate)
            path = self.root / f"modified-{i}.json"
            save(path, candidate)
            with self.assertRaisesRegex(ValueError, "protocol drift"):
                policy.check(path, digest(path.read_bytes()))

    def test_bound_prompt_excludes_targets_test_metadata_and_approval(self):
        _, goal, used = agent.fixed_query(TASK)
        data = json.loads(goal)
        self.assertEqual(data.keys(), {"issue", "matches", "reply"})
        self.assertEqual(data["matches"][0].keys(), {"rank", "path", "symbol", "code"})
        self.assertLess(used, agent.EVIDENCE_BYTES)
        task = replace(TASK, target="src/example/title.py")
        self.assertEqual(agent.fixed_query(task)[1], goal)
        self.assertNotIn("path", agent.locator.query_goal(task.issue))
