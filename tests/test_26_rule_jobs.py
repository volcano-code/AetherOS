"""Rule-only mode goes through the same approvals and cannot silently promote to a model."""

from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from aetheros.approvals import ApprovalError
from aetheros.workbench import linked_jobs, native_tests
import test_nineteen_policy as prior
import test_22_approval as cycle
import test_23_jobs as delivery


class RuleJobs(TestCase):
    setUp = cycle.SecondReview.setUp
    refresh = cycle.SecondReview.refresh
    wait = cycle.SecondReview.wait
    send = cycle.SecondReview.send
    attach = delivery.DeliveryJobs.attach
    restart = delivery.DeliveryJobs.restart
    operate = delivery.DeliveryJobs.operate

    def body(self, action="lexical"):
        return dict(
            action=action,
            repo=self.repo.key,
            issue="add_units",
            id=uuid4().hex,
            examples=json.dumps(prior.QUANTITY),
        )

    def propose(self, action):
        self.service.profiles.clear()
        self.service.auto_models = []
        body = self.body(action)
        with prior.offline([]) as prompts:
            self.send(body)
            review = self.wait("review")
            self.send(body, status=409)
        self.assertFalse(prompts)
        public = self.send()["jobs"][0]
        self.assertTrue(public["rules_only"])
        self.assertNotIn("examples", json.dumps(public))
        self.assertEqual(public["model"], action)
        attempt = public["attempts"][0]
        self.assertEqual(attempt["summary"]["decision"]["origin"], "grammar")
        self.assertEqual(attempt["tokens"], 0)
        self.assertFalse(attempt["summary"]["turns"])
        self.assertFalse(attempt["summary"]["steps"])
        return review

    def test_model_free_actions_require_explicit_failure_and_cannot_accept_model_fields(self):
        self.assertEqual(self.send()["rule_policy"]["routes"], ["lexical", "rules"])
        body = self.body()
        self.send(dict(body, model="q8"), status=400)
        self.send(dict(body, id="bad"), status=400)
        for rows in ([], [dict(args=[3, 2], expected=5)], [dict(prior.QUANTITY[0], expected=1)]):
            self.send(dict(body, examples=json.dumps(rows)), status=400)
        self.assertFalse(self.send()["jobs"])

    def test_lexical_without_generator_or_encoder_preserves_approval_and_rollback_boundaries(self):
        self.attach()
        self.service.vectors.encode = lambda _: self.fail("no encoder")
        review = self.propose("lexical")
        self.send(dict(review, action="accept"), status=409)
        self.send(dict(review, action="bundle"), status=409)
        self.operate(review, "test", "passed")
        self.send(dict(review, action="bundle"), status=409)
        self.restart()
        self.operate(review, "accept", "verified")
        doc = self.send(dict(review, action="bundle"))
        self.assertEqual(doc["package"]["proposal"]["origin"], "grammar")
        self.assertIsNone(doc["package"]["proposal"]["model"])
        self.assertEqual(doc["package"]["proposal"]["tokens"], 0)
        self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_hybrid_requires_test_approval_and_known_failure_does_not_use_the_agent(self):
        review = self.propose("rules")
        self.assertTrue(self.service.vectors.encode.seen)
        self.refresh()
        with patch.object(
            native_tests, "run", side_effect=lambda p, s: cycle.completed(p, s, 1)
        ) as run:
            self.send(dict(review, action="test"))
            self.wait("failed")
            self.send(dict(review, action="revise", proposal=uuid4().hex), status=409)
            self.send(dict(review, action="correct"), status=409)
            self.send(dict(review, action="test"), status=409)
            self.assertEqual(run.call_count, 2)

    def test_changed_examples_routes_or_policy_flags_invalidate_the_review(self):
        review = self.propose("lexical")
        job = self.service.history()[0][review["id"]]
        for change in (
            dict(model="rules"),
            dict(model="q8"),
            dict(public_examples="[]"),
            dict(rules_only=False),
            dict(recover=True),
            dict(resolve=False),
        ):
            with self.subTest(change=change), self.assertRaises(ApprovalError):
                linked_jobs.candidate(self.repo, dict(deepcopy(job), **change))
        self.send(dict(review, action="reject"))
        self.wait("denied")
        self.send(dict(review, action="test"), status=409)
