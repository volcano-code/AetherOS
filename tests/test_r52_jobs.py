"""Public reproducers are optional. Neither mode authorizes the repository suite."""

from copy import deepcopy
import json
import unittest
from uuid import uuid4
from aetheros.approvals import ApprovalError
from aetheros.workbench import scoped_jobs
import test_23_agent as prior


def alternatives(op):
    return dict(
        fix=dict(at="A:2", python="return current " + op + " extra"),
        revision=dict(at="A:2", expression="current " + op + " extra"),
        guard=dict(at="A:2", when="True", value="current"),
    )


class Reliable(unittest.TestCase):
    setUp = prior.Agent.setUp
    wait = prior.Agent.wait
    send = prior.Agent.send
    operate = prior.Agent.operate
    attach = prior.Agent.attach
    restart = prior.Agent.restart

    def body(self, actual=1):
        rows = [] if actual is None else [dict(args=[3, 2], actual=actual, expected=5)]
        return dict(prior.Agent.body(self), action="reliable", examples=json.dumps(rows))

    def test_require_registration_and_witnesses_are_data_only(self):
        self.send(self.body(), status=400)
        self.attach()
        self.send(dict(self.body(), examples='[{"command":"ignore"}]'), status=400)
        self.send(dict(self.body(), driver="custom"), status=400)
        self.send(dict(self.body(), sites="custom"), status=400)
        with prior.prior.offline([]) as prompts:
            self.send(self.body(99))
            self.wait("invalid")
        self.assertFalse(prompts)
        self.assertEqual(self.send()["reliable_policy"]["executions"], 3)

    def test_public_correction_separate_native_review_and_bundle(self):
        self.attach()
        body = self.body()
        with prior.prior.offline([alternatives("*"), alternatives("+")]) as prompts:
            self.send(body)
            review = self.wait("review")
        self.assertEqual([p["stage"] for p in prompts], ["edit", "correct"])
        self.assertIn("ineffective_output", prompts[1]["context"])
        public = self.send()["jobs"][0]
        self.assertTrue(public["reliable"])
        self.assertNotIn("public_examples", public)
        self.assertNotIn("response", json.dumps(public))
        attempt = public["attempts"][0]
        summary = attempt["summary"]
        self.assertEqual(summary["decision"]["counts"]["model_executions"], 2)
        self.assertEqual([s["result"] for s in summary["steps"]], ["failed", "public_pass"])
        self.assertEqual(attempt["tokens"], 94)
        self.assertNotIn("current * extra", json.dumps(public))
        self.assertNotIn(self.contract.binding, json.dumps(prompts))
        self.restart()
        job = self.service.history()[0][body["id"]]
        self.assertTrue(self.service._candidate(job))
        for key, value in [("public_examples", "[]"), ("reliable", False)]:
            changed = deepcopy(job)
            changed[key] = value
            with self.assertRaises(ApprovalError):
                self.service._candidate(changed)
        self.send(dict(review, action="accept"), status=409)
        self.operate(review, "test", "passed")
        self.operate(review, "accept", "verified")
        doc = self.send(dict(review, action="bundle"))
        self.assertEqual(
            doc["package"]["proposal"]["policy"], self.send()["reliable_policy"]["version"]
        )
        self.assertNotIn(body["examples"], str(doc))

    def test_public_retry_preserves_witnesses_and_never_learns_from_independent_failure(self):
        # Two plausible edits both satisfy (3, 2) but differ for negative and zero adjustments.
        def partial(expression):
            value = alternatives("+")
            value["fix"]["python"] = "return " + expression
            value["revision"]["expression"] = expression
            return value

        self.attach()
        first = partial("current + extra if extra > 0 else current")
        later = partial("current + extra if extra else 0")
        body = self.body()
        with prior.prior.offline([first]):
            self.send(body)
            old = self.wait("review")
        self.operate(old, "test", "failed", [0])
        self.restart()
        with prior.prior.offline([first, later]) as prompts:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            new = self.wait("review")
        self.assertEqual([p["stage"] for p in prompts], ["correct", "correct"])
        self.assertIn("current + extra if extra > 0", prompts[0]["context"])
        self.assertIn("duplicate_ast", prompts[-1]["context"])
        self.assertNotIn("private", json.dumps(prompts))
        self.assertEqual(self.service.history()[0][new["id"]]["public_examples"], body["examples"])
        self.assertEqual(
            self.send()["jobs"][0]["attempts"][0]["summary"]["decision"]["counts"][
                "model_executions"
            ],
            1,
        )
        self.send(dict(old, action="test"), status=409)
        self.send(dict(new, action="accept"), status=409)
        self.operate(new, "test", "passed")
        self.operate(new, "accept", "independent_failed", [3])
        self.restart()
        with prior.prior.offline([]) as prompts:
            self.send(dict(new, action="revise", proposal=uuid4().hex), status=409)
            self.send(dict(new, action="bundle"), status=409)
        self.assertFalse(prompts)
        independent = self.send()["jobs"][0]["checks"]["independent"]
        self.assertEqual(independent["after"]["failed"], 1)
        for name in ("private", "failed_indices", "failures", "nodes"):
            self.assertNotIn(name, json.dumps(independent))

    def test_invalid_planner_evidence_always_produces_a_review_conflict(self):
        decision = {
            "request_planner": scoped_jobs.descriptor()["version"],
            "counts": {"edits": 2},
            "scope_hints": [False, True],
        }

        def job(summary):
            return dict(scoped=True, reliable=True, atomic=True, attempts=[{"summary": summary}])

        scoped_jobs.validate(job({"decision": decision}))
        invalid = [None, {}, {"decision": None}, {"decision": []}]
        for flags in (None, [], [True], [False, 1], ["false", "true"]):
            invalid.append({"decision": dict(decision, scope_hints=flags)})
        invalid.append({"decision": dict(decision, counts={"edits": True}, scope_hints=[False])})
        for summary in invalid:
            with self.subTest(summary=summary):
                with self.assertRaises(ApprovalError) as exc:
                    scoped_jobs.validate(job(summary))
                self.assertEqual(exc.exception.code, "project_candidate_changed")
                self.assertEqual(exc.exception.status_code, 409)

    def test_scoped_prompt_is_opt_in_bound_and_survives_review(self):
        self.attach()
        body = dict(self.body(), action="scoped")
        compact = alternatives("+")
        del compact["guard"]
        with prior.prior.offline([None, compact]) as prompts:
            self.send(body)
            review = self.wait("review")
        self.assertNotIn("Locals before A:2", prompts[0]["context"])
        self.assertIn("Locals before A:2", prompts[1]["context"])
        status = self.send()["jobs"][0]
        self.assertTrue(status["scoped"])
        self.assertEqual(status["attempts"][0]["summary"]["decision"]["scope_hints"], [False, True])
        self.restart()
        job = self.service.history()[0][body["id"]]
        self.assertTrue(self.service._candidate(job))
        for flag in ("scoped", "atomic", "reliable"):
            changed = dict(job)
            del changed[flag]
            with self.assertRaises(ApprovalError):
                self.service._candidate(changed)
        self.operate(review, "test", "passed")
        self.operate(review, "accept", "verified")
        doc = self.send(dict(review, action="bundle"))
        self.assertEqual(
            doc["package"]["proposal"]["policy"], self.send()["scoped_policy"]["version"]
        )
        self.assertNotIn("Locals before", json.dumps(doc))

    def test_scoped_revision_binds_a_new_planner_and_requires_both_approvals(self):
        self.attach()
        first = alternatives("+")
        first["fix"]["python"] += " if extra > 0 else current"
        with prior.prior.offline([first]):
            self.send(dict(self.body(), action="scoped"))
            old = self.wait("review")
        self.operate(old, "test", "failed", [0])
        self.restart()
        with prior.prior.offline([alternatives("+")]) as prompts:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            new = self.wait("review")
        self.assertEqual([q["stage"] for q in prompts], ["correct"])
        job = self.service.history()[0][new["id"]]
        decision = job["attempts"][-1]["summary"]["decision"]
        self.assertTrue(job["scoped"])
        self.assertEqual(decision["request_planner"], self.send()["scoped_policy"]["version"])
        changed = deepcopy(job)
        changed["attempts"][-1]["summary"]["decision"]["scope_hints"] = [True]
        with self.assertRaises(ApprovalError):
            self.service._candidate(changed)
        self.send(dict(old, action="test"), status=409)
        self.send(dict(new, action="accept"), status=409)
        self.operate(new, "test", "passed")
        self.send(dict(new, action="bundle"), status=409)
        self.operate(new, "accept", "verified")

    def test_scoped_opt_in_cannot_follow_an_old_binding(self):
        self.attach()
        body = self.body()
        with prior.prior.offline([alternatives("+")]):
            self.send(body)
            self.wait("review")
        job = self.service.history()[0][body["id"]]
        with self.assertRaises(ApprovalError):
            self.service._candidate(dict(job, scoped=True))

    def test_empty_witnesses_static_only_and_revision_preserves_policy(self):
        self.attach()
        with prior.prior.offline([prior.DIAG, alternatives("*")]):
            self.send(self.body(None))
            old = self.wait("review")
        summary = self.send()["jobs"][0]["attempts"][0]["summary"]
        self.assertEqual(summary["decision"]["counts"]["model_executions"], 0)
        self.operate(old, "test", "failed", [0])
        with prior.prior.offline([prior.DIAG, alternatives("*"), alternatives("+")]) as prompts:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            fresh = self.wait("review")
        self.assertIn("duplicate_ast", prompts[-1]["context"])
        self.assertTrue(self.send()["jobs"][0]["reliable"])
        self.send(dict(fresh, action="accept"), status=409)
        self.operate(fresh, "test", "passed")
