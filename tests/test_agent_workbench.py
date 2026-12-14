"""Scripted native messages for control-flow tests only. Never count as model scores."""

from contextlib import contextmanager
from functools import partial
import json
from threading import Event
import unittest
from unittest.mock import patch

from aetheros.approvals import ApprovalError
from aetheros.evaluation.agent_cases import DEMOS, PUBLIC, references
from aetheros.evaluation.catalog import TASKS
from aetheros.retrieval.index import Index
from aetheros.retrieval.protocol import invoke
from aetheros.tasks import agent_turn as agent
from aetheros.tasks.model_proposal import ProposalRejected
import test_workbench_worker as support


@contextmanager
def peer(image, files, target, revision, cancel):
    index = Index(files, target)
    assert index.revision == revision and isinstance(cancel, Event)
    assert not any("test" in p for p in files)

    class FakePeer:
        def call(self, name, args):
            return invoke(index, name, args)

    client = FakePeer()
    client.image_id, client.cancel = image, cancel
    yield client


def reply(name, **args):
    return {"manifest": agent.local.q.PIN, "version": "0.13.4", "elapsed_ns": 1, "response": {
        "model": agent.local.q.MODEL, "done": True, "done_reason": "stop",
        "prompt_eval_count": 101, "eval_count": 20,
        "message": {"role": "assistant", "content": "",
                    "tool_calls": [{"function": {"name": name, "arguments": args}}]}}}


def propose(code):
    return reply("propose", replacement=code, explanation="Synthetic test")


def refund():
    return [reply("search"), reply("read", rank=1), propose(PUBLIC["refund_east"].reference)]


class AgentTests(unittest.TestCase):
    def setUp(self):
        w = self.worker = support.WorkerTests()
        self.addCleanup(w.doCleanups)
        with patch.object(support, "initialize", partial(support.initialize, agent=True)):
            w.setUp()
        self.enterContext(patch("aetheros.workbench.worker._provider", side_effect=AssertionError))
        self.transport = self.enterContext(patch("scripts.ci.retrieval_transport.connect", peer))
        self.chat = self.enterContext(patch.object(agent.local, "_chat"))

    def detail(self):
        w = self.worker
        return w.queue.get_workflow(w.principal, w.identifier)

    def test_real_ledger_two_approvals_per_round_and_only_verified_feedback(self):
        w = self.worker
        task = TASKS["config"]
        self.chat.side_effect = [propose(task.first), propose(task.reference)]
        w.submit()
        w.reach("awaiting_edit")
        w.decide()
        w.development(good=False)
        w.reach("awaiting_test")
        w.decide()
        w.restart()
        job = w.reach("awaiting_edit")
        self.assertEqual(2, job["round"])
        prompt = self.chat.call_args.args[0]["messages"][-1]["content"]
        data = json.loads(prompt)["issue"]
        self.assertEqual(data["revision"], job["base_commit"])
        self.assertEqual(data["repair"]["previous_replacement"], task.first)
        self.assertEqual(data["repair"]["feedback_codes"], job["rounds"][0]["feedback_codes"])
        self.assertEqual(data["repair"]["evidence_digest"], job["rounds"][0]["evidence_digest"])
        self.assertNotIn("stdout", prompt)
        self.assertNotIn(task.independent.inputs, prompt)
        w.decide()
        w.development(good=True)
        w.reach("awaiting_test")
        w.decide()
        w.reach("awaiting_delivery")
        w.decide()
        self.assertEqual(5, len(w.reach("published")["reviews"]))
        self.assertEqual(2, self.chat.await_count)

    def test_model_evidence_scoped_to_owner_task_and_version(self):
        w = self.worker
        self.chat.side_effect = refund()
        w.submit(23)
        w.reach("awaiting_edit")
        w.restart()
        row, = self.detail()["agent_rounds"]
        hit, = row["citations"]
        self.assertEqual(hit["path"], "src/refunds.py")
        self.assertNotIn(hit["text"], str(self.chat.call_args_list[1]))
        self.assertEqual(json.loads(self.chat.call_args.args[0]["messages"][-1]["content"])["evidence"], [hit])
        self.assertNotEqual(hit["revision"], agent.snapshot(PUBLIC["refund_west"])[1].revision)
        with self.assertRaises(ApprovalError):
            w.queue.get_workflow(w.queue.credentials.authenticate(w.peer.token), w.identifier)
        w.decide(False)
        self.assertEqual(0, w.queue.trace(w.principal, w.reach("denied")["id"])["dispatches"])
        self.assertEqual(3, self.chat.await_count)

    def test_changed_policy_blocks_review_and_dispatch(self):
        w = self.worker
        self.chat.side_effect = refund()
        w.submit(23)
        job = w.reach("awaiting_edit")
        source = w.host.services(job).tests.workspace.root
        (source / agent.RULE).write_text(references(PUBLIC["refund_west"])[agent.RULE])
        view = w.inbox.get_review(w.principal, job["review_id"])
        self.assertEqual(view["reason"], "evidence_changed")
        self.assertEqual(w.reach("blocked")["reason"], "evidence_changed")
        self.assertEqual((source / "solution.py").read_text(), PUBLIC["refund_east"].before)

    def test_drift_after_approval_cannot_write(self):
        w = self.worker
        self.chat.side_effect = refund()
        w.submit(23)
        job = w.reach("awaiting_edit")
        w.decide()
        source = w.host.services(job).tests.workspace.root
        (source / agent.RULE).write_text("NEW = 1\n")
        self.assertEqual(w.reach("blocked")["reason"], "evidence_changed")
        self.assertEqual((source / "solution.py").read_text(), PUBLIC["refund_east"].before)

    def test_no_hits_and_controlled_stop(self):
        w = self.worker
        self.chat.side_effect = [reply("search"), reply("stop", reason="missing_evidence")]
        w.submit(25)
        self.assertEqual(w.reach("blocked")["reason"], "missing_evidence")
        self.assertEqual(self.detail()["agent_rounds"][0]["steps"][0]["count"], 0)
        self.assertFalse(w.job()["reviews"])

    def test_untrusted_actions_cannot_start_review_or_retry(self):
        w = self.worker
        cases = [
            ([refund()[-1]], "missing_evidence"),
            ([reply("search"), reply("search")], "repeat_action"),
            ([reply("read", rank=1)], "invalid_rank"),
            ([reply("search"), reply("read", rank=2)], "invalid_rank"),
            ([reply("read", rank=True)], "invalid_action"),
            ([reply("search", path="tests/test_contract.py")], "invalid_action"),
            ([reply("stop", reason="unexpected")], "invalid_action"),
            ([reply("search"), reply("read", rank=1), reply("read", rank=1)], "repeat_action"),
        ]
        for replies, code in cases:
            with self.subTest(code=code):
                self.chat.side_effect = replies
                w.submit(23)
                self.assertEqual(w.reach("blocked")["reason"], code)
                self.assertEqual(w.job()["provider_attempts"], len(replies))
                self.assertFalse(w.job()["reviews"])

    def test_limit_and_multiple_actions_fail_before_dispatch(self):
        turn = object.__new__(agent.AgentTurn)
        turn.steps = [{}] * agent.STEPS
        with self.assertRaisesRegex(ProposalRejected, "step_limit"):
            turn._observe(None, "search", {}, {})
        with self.assertRaises(ProposalRejected):
            agent.parse_action({"tool_calls": [{}, {}]})
        self.assertFalse(set(DEMOS) & set(TASKS))

    def test_timeout_never_releases_second_turn(self):
        w = self.worker
        self.chat.side_effect = TimeoutError
        w.submit(23)
        self.assertEqual(w.reach("unknown")["reason"], "deadline")
        self.assertEqual(1, self.chat.await_count)
