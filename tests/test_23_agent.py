"""Issue-only repair and deliberate negative controls share identical approval checks."""

import json
import unittest
from uuid import uuid4
from unittest.mock import patch

from aetheros.approvals import ApprovalError
from aetheros.workbench import native_partition
import test_nineteen_policy as prior
import test_23_jobs as existing

DIAG = dict(read_function="1")


def edit(expression):
    return dict(edits=[dict(at="2", op="replace", new="return " + expression)])


GOOD = edit("current + extra")
BAD = edit("current * extra")


class Agent(unittest.TestCase):
    setUp = existing.DeliveryJobs.setUp
    wait = existing.DeliveryJobs.wait
    send = existing.DeliveryJobs.send
    operate = existing.DeliveryJobs.operate
    attach = existing.DeliveryJobs.attach
    restart = existing.DeliveryJobs.restart

    def body(self, manual=False):
        value = dict(
            repo=self.repo.key, issue="add_units", model="q8", id=uuid4().hex, action="deliver"
        )
        if manual:
            choice = self.send(dict(action="search", repo=self.repo.key, issue=value["issue"]))[
                "hits"
            ][0]["choice"]
            value.update(action="propose", choice=choice, edits=json.dumps(BAD["edits"]))
        return value

    def test_requires_bound_suite_and_rejects_client_supplied_probes_or_source(self):
        with prior.offline([]):
            self.send(self.body(), status=400)
            self.attach()
            self.send(dict(self.body(), examples="[]"), status=400)
            self.send(dict(self.body(), contract=self.contract.binding), status=400)
            self.send(dict(self.body(True), choice="1" * 64), status=400)
            self.send(dict(self.body(True), edits="{}"), status=400)

    def test_model_fixes_against_unmodified_parent_after_invalid_line(self):
        self.attach()
        body = self.body()
        with (
            prior.offline([DIAG, edit("current - extra"), GOOD]) as prompts,
            patch.object(native_partition, "run") as worker,
        ):
            self.send(body)
            review = self.wait("review")
            self.assertFalse(worker.called)
            self.send(body, status=409)
        self.assertEqual(["diagnose", "edit", "correct"], [p["stage"] for p in prompts])
        self.assertIn("unchanged", prompts[2]["context"])
        self.assertNotIn("tests/", json.dumps(prompts))
        self.assertNotIn(self.contract.binding, json.dumps(prompts))
        latest = self.send()["jobs"][0]
        attempt = latest["attempts"][0]
        self.assertIn("+    return current + extra", attempt["diff"])
        self.assertEqual(attempt["tokens"], 47 * 3)
        self.assertNotIn("response", json.dumps(latest))
        self.assertEqual(attempt["summary"]["decision"]["origin"], "model")
        self.assertEqual(attempt["summary"]["decision"]["counts"]["model_executions"], 0)
        self.restart()
        self.operate(review, "test", "passed")
        self.operate(review, "accept", "verified")
        job = self.service.history()[0][body["id"]]
        change = job["attempts"][-1]
        for k, v in (("edits", BAD["edits"]), ("diff", "altered"), ("receipt", "0" * 64)):
            old = change[k]
            change[k] = v
            with self.assertRaises(ApprovalError):
                self.service._candidate(job)
            change[k] = old

    def test_human_negative_control_then_feedback_requires_a_new_candidate(self):
        self.attach()
        with prior.offline([]) as prompts:
            self.send(self.body(True))
            old = self.wait("review")
        self.assertFalse(prompts)
        job = self.send()["jobs"][0]
        self.assertEqual(job["attempts"][0]["summary"]["decision"]["origin"], "operator")
        self.operate(old, "test", "failed", [0])
        with prior.offline([DIAG, BAD, GOOD]) as prompts:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            new = self.wait("review")
        self.assertIn("current * extra", prompts[1]["context"])
        self.assertIn("duplicate_ast", prompts[2]["context"])
        self.assertNotIn("private", json.dumps(prompts))
        self.assertNotIn("checks", self.send()["jobs"][0])
        self.assertEqual(
            self.send()["jobs"][0]["attempts"][0]["summary"]["decision"]["origin"], "model"
        )
        self.send(dict(new, action="accept"), status=409)
        self.operate(new, "test", "passed")
        self.operate(new, "accept", "verified")
