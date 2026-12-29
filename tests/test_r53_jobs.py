"""Workbench flow. No implicit repository tests, hidden input disclosure or planner downgrade."""

from copy import deepcopy
import json
import unittest
from uuid import uuid4

from aetheros.approvals import ApprovalError
from aetheros.workbench import causal_jobs
import test_23_agent as base
from test_r53_agent import edit, plan


class EvidenceCard(unittest.TestCase):
    def test_public_summary_maps_control_flow_and_omits_private_values(self):
        record = dict(
            stage="reconsider",
            layer="evidence",
            status="diagnosed",
            error=None,
            executed=False,
            plan=dict(
                at="A:6",
                tool="branch",
                fault="boundary",
                goal="number",
                invariant="private free text",
            ),
            evidence=dict(
                failed=[2],
                stable=[0, 1],
                edges={"true": [2]},
                unseen=["false"],
                controls=[["A:2", "body"]],
                repeated=True,
                definitions=["A:3"],
                uses=["B:4"],
                calls=["B:2"],
                recursive_defaults=["private_name"],
                reads=["private data"],
            ),
            turn=dict(usage=dict(total_tokens=52), elapsed_ms=700, response="private message"),
        )
        step = causal_jobs._step(3, record)
        self.assertNotIn("private", json.dumps(step))
        self.assertEqual(step["goal"], "number")
        evidence = step["evidence"]
        self.assertEqual(evidence["unseen"], ["false"])
        self.assertEqual(evidence["controls"], [["A:2", "body"]])
        self.assertEqual(evidence["calls"], ["B:2"])
        self.assertEqual(evidence["uses"], ["B:4"])
        self.assertEqual(evidence["omitted"], 1)
        self.assertIs(evidence["repeated"], True)


class Workbench(unittest.TestCase):
    setUp = base.Agent.setUp
    send = base.Agent.send
    wait = base.Agent.wait
    operate = base.Agent.operate
    attach = base.Agent.attach
    restart = base.Agent.restart

    def body(self):
        return dict(
            base.Agent.body(self),
            action="causal",
            examples=json.dumps([dict(args=[3, 2], actual=1, expected=5)]),
        )

    def test_demands_an_explicit_reproduction_before_model_use(self):
        self.send(self.body(), status=400)
        self.attach()
        with base.prior.offline([]) as requests:
            for raw in ["[]", "{}", '[{"command":"x"}]']:
                self.send(dict(self.body(), examples=raw), status=400)
            self.send(dict(self.body(), examples='[{"args":[3,2],"actual":99,"expected":5}]'))
            self.wait("invalid")
        self.assertEqual(requests, [])
        self.assertEqual(self.send()["causal_policy"]["diagnostics"], 2)

    def test_persisted_proposal_and_bound_evidence(self):
        self.attach()
        body = self.body()
        with base.prior.offline(
            [
                plan(),
                edit("return current * extra"),
                plan("boundary", "branch"),
                edit("return current + extra"),
            ]
        ) as qs:
            self.send(body)
            approval = self.wait("review")
        self.assertEqual([q["stage"] for q in qs], ["diagnose", "edit", "reconsider", "correct"])
        self.assertNotIn(self.contract.binding, json.dumps(qs))
        self.restart()
        item = self.send()["jobs"][0]
        self.assertTrue(item["causal"])
        self.assertNotIn("public_examples", item)
        for private in (
            "counterexample",
            "response",
            "combine the two operands",
            "current * extra",
        ):
            self.assertNotIn(private, json.dumps(item))
        last = item["attempts"][-1]
        self.assertEqual(last["tokens"], 4 * 47)
        info = last["summary"]
        self.assertEqual(
            info["decision"]["counts"],
            dict(diagnostics=2, edits=2, model_executions=2, rule_executions=0),
        )
        self.assertEqual(
            [s["result"] for s in info["steps"]],
            ["diagnosed", "failed", "diagnosed", "public_pass"],
        )
        self.assertEqual(info["steps"][0]["evidence"]["failed"], 1)
        job = self.service.history()[0][body["id"]]
        self.assertTrue(self.service._candidate(job))
        for change in [
            lambda j: j.pop("causal"),
            lambda j: j.update(scoped=True),
            lambda j: j.update(atomic=False),
            lambda j: j.update(reliable=False),
            lambda j: j.update(public_examples="[]"),
            lambda j: j["attempts"][0]["summary"]["steps"][0]["evidence"].update(failed=99),
            lambda j: j["attempts"][0]["summary"]["decision"].update(policy="R5-02.1"),
        ]:
            modified = deepcopy(job)
            change(modified)
            with self.assertRaises(ApprovalError):
                self.service._candidate(modified)
        self.send(dict(approval, action="accept"), status=409)
        self.operate(approval, "test", "passed")
        self.operate(approval, "accept", "verified")
        package = self.send(dict(approval, action="bundle"))["package"]
        self.assertEqual(package["proposal"]["policy"], causal_jobs.descriptor()["version"])
        self.assertNotIn(body["examples"], str(package))

    def test_new_review_retains_diagnostic_mode_and_blocks_private_feedback(self):
        self.attach()
        body = self.body()
        first = edit("return current + extra if extra > 0 else current")
        later = edit("return current + extra if extra else 0")
        with base.prior.offline([plan(), first]):
            self.send(body)
            old = self.wait("review")
        self.operate(old, "test", "failed", [0])
        self.restart()
        with base.prior.offline([plan(), first, later]) as requests:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            new = self.wait("review")
        self.assertTrue(self.send()["jobs"][0]["causal"])
        self.assertEqual([q["stage"] for q in requests], ["diagnose", "edit", "correct"])
        self.assertIn("duplicate_ast", requests[-1]["context"])
        self.assertNotIn("private", json.dumps(requests))
        self.operate(new, "test", "passed")
        self.operate(new, "accept", "independent_failed", [3])
        with base.prior.offline([]) as requests:
            self.send(dict(new, action="revise", proposal=uuid4().hex), status=409)
            self.send(dict(new, action="bundle"), status=409)
        self.assertFalse(requests)
