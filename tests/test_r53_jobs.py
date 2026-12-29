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

    def test_require_public_examples_for_retry_and_preserve_selection_attribution(self):
        body = dict(self.body(), action="causal_retry")
        self.attach()
        self.assertEqual(self.send()["retry_policy"]["version"], "R5-03.2")
        with base.prior.offline(
            [edit("return current * extra"), dict(pick="M1", prediction="all")]
        ) as prompts:
            self.send(dict(body, examples="[]"), status=400)
            self.send(body)
            approval = self.wait("review")
        self.assertEqual([p["stage"] for p in prompts], ["edit", "reconsider"])
        self.assertNotIn("private", json.dumps(prompts))
        self.restart()
        item = self.send()["jobs"][0]
        self.assertTrue(item["retry"])
        attempt = item["attempts"][-1]
        self.assertEqual(attempt["tokens"], 2 * 47)
        summary = attempt["summary"]
        self.assertEqual(summary["turns"], 2)
        self.assertEqual(summary["decision"]["method"], "selected")
        self.assertEqual(summary["decision"]["origin"], "grammar")
        self.assertEqual(
            summary["decision"]["counts"],
            dict(edits=2, written=1, diagnostics=1, model_executions=1, rule_executions=1),
        )
        step = summary["steps"][-1]
        self.assertEqual(step["intervention"], "arithmetic")
        self.assertEqual(summary["steps"][0]["witnesses"], ["still"])
        self.assertEqual(step["witnesses"], ["fixed"])
        self.assertEqual(
            step["route"], dict(offered=1, choice="M1", prediction="all", outcome="all", error=None)
        )
        self.assertEqual(step["tokens"], 47)
        for private in ("counterexample", "response", "public_examples", "current * extra"):
            self.assertNotIn(private, json.dumps(item))
        job = self.service.history()[0][body["id"]]
        self.assertTrue(self.service._candidate(job))
        for change in [
            lambda j: j.pop("retry"),
            lambda j: j["attempts"][0]["summary"]["decision"].update(method="written"),
            lambda j: j["attempts"][0]["summary"]["steps"][-1]["route"].update(choice="write"),
        ]:
            copy = deepcopy(job)
            change(copy)
            with self.assertRaises(ApprovalError):
                self.service._candidate(copy)
        self.send(dict(approval, action="accept"), status=409)
        self.operate(approval, "test", "passed")
        self.operate(approval, "accept", "verified")
        package = self.send(dict(approval, action="bundle"))["package"]
        self.assertEqual(package["proposal"]["policy"], "R5-03.2")
        self.assertEqual(package["proposal"]["origin"], "grammar")
        self.assertEqual(package["proposal"]["selected_by"], "q8")
        self.assertNotIn(body["examples"], str(package))

    def test_module_mode_requires_actual_binds_the_snapshot_and_survives_revision(self):
        self.attach()
        self.assertEqual(self.send()["context_policy"]["version"], "R5-03.3")
        body = dict(self.body(), action="causal_context")
        with base.prior.offline([edit("return current + extra if extra > 0 else current")]) as qs:
            self.send(dict(body, examples='[{"args":[3,2],"expected":5}]'), status=400)
            self.send(body)
            old = self.wait("review")
        self.assertEqual(len(qs), 1)
        self.operate(old, "test", "failed", [0])
        self.restart()
        with base.prior.offline([edit("return current + extra")]) as qs:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            new = self.wait("review")
        self.assertEqual(len(qs), 1)
        item = self.send()["jobs"][0]
        self.assertTrue(item["module_context"])
        self.assertTrue(item["retry"])
        decision = item["attempts"][0]["summary"]["decision"]
        self.assertEqual(decision["policy"], "R5-03.3")
        self.assertEqual(decision["constants"]["lines"], [])
        self.assertNotIn("prefix", str(decision))
        job = self.service.history()[0][item["id"]]
        for change in [
            lambda j: j.pop("module_context"),
            lambda j: j.pop("retry"),
            lambda j: j["attempts"][0]["summary"]["decision"]["constants"].update(lines=[1]),
        ]:
            bad = deepcopy(job)
            change(bad)
            with self.assertRaises(ApprovalError):
                self.service._candidate(bad)
        self.operate(new, "test", "passed")
        self.operate(new, "accept", "verified")
        package = self.send(dict(new, action="bundle"))["package"]
        self.assertEqual(package["proposal"]["policy"], "R5-03.3")
        self.assertEqual(package["proposal"]["origin"], "model")

    def test_declining_options_tracks_two_requests_on_one_edit(self):
        body = dict(self.body(), action="causal_retry")
        self.attach()
        with base.prior.offline(
            [
                edit("return current * extra"),
                dict(pick="write", prediction="partial"),
                edit("return current + extra"),
            ]
        ):
            self.send(body)
            self.wait("review")
        summary = self.send()["jobs"][0]["attempts"][-1]["summary"]
        self.assertEqual(summary["decision"]["method"], "written")
        self.assertEqual(summary["decision"]["counts"]["edits"], 2)
        self.assertEqual(summary["decision"]["counts"]["written"], 2)
        self.assertEqual(summary["turns"], 3)
        self.assertEqual(summary["steps"][-1]["tokens"], 2 * 47)
        self.assertEqual(summary["steps"][-1]["route"]["choice"], "write")

    def test_approved_project_retry_does_not_downgrade_or_leak_private_results(self):
        self.attach()
        body = dict(self.body(), action="causal_retry")
        first = edit("return current + extra if extra > 0 else current")
        with base.prior.offline([first]):
            self.send(body)
            old = self.wait("review")
        self.operate(old, "test", "failed", [0])
        self.restart()
        with base.prior.offline([first, dict(pick="M1", prediction="all")]) as prompts:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            new = self.wait("review")
        self.assertTrue(self.send()["jobs"][0]["retry"])
        self.assertIn("duplicate_ast", prompts[-1]["context"])
        self.assertNotIn("private", json.dumps(prompts))
        self.operate(new, "test", "passed")
        self.operate(new, "accept", "verified")
        self.assertEqual(self.send(dict(new, action="bundle"))["package"]["proposal"]["round"], 2)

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
