"""End-to-end HTTP contract for review-only multi-site proposals."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4
from aetheros.approvals import ApprovalError
from aetheros.workbench import native_partition
import test_23_agent as prior
from test_21_native import commit


def answer(new):
    return dict(edits=[dict(at="A:2", op="replace", new=new)])


GOOD = answer("return current + extra")
BAD = answer("return current * extra")


class Compose(unittest.TestCase):
    setUp = prior.Agent.setUp
    wait = prior.Agent.wait
    send = prior.Agent.send
    operate = prior.Agent.operate
    attach = prior.Agent.attach
    restart = prior.Agent.restart

    def body(self):
        return dict(prior.Agent.body(self), action="compose")

    def test_unbound_or_client_selected_locations_are_rejected(self):
        self.send(self.body(), status=400)
        self.attach()
        self.send(dict(self.body(), sites="{}"), status=400)
        self.assertEqual(self.send()["atomic_policy"]["executions"], 0)

    def test_feedback_requires_new_authority_and_an_independent_check(self):
        self.attach()
        with prior.prior.offline([prior.DIAG, BAD]):
            self.send(self.body())
            old = self.wait("review")
        self.operate(old, "test", "failed", [0])
        with prior.prior.offline([prior.DIAG, BAD, GOOD]) as prompts:
            self.send(dict(old, action="revise", proposal=uuid4().hex))
            fresh = self.wait("review")
        self.assertIn("duplicate_ast", prompts[-1]["context"])
        self.assertNotIn("private", json.dumps(prompts))
        self.send(dict(fresh, action="accept"), status=409)
        self.operate(fresh, "test", "passed")
        self.operate(fresh, "accept", "independent_failed", [3])
        self.send(dict(fresh, action="bundle"), status=409)

    def test_after_two_invalid_edits_last_request_only_needs_an_expression(self):
        self.attach()
        with prior.prior.offline(
            [
                prior.DIAG,
                answer("return ("),
                answer("return ("),
                dict(at="A:2", expression="current + extra"),
            ]
        ) as prompts:
            self.send(self.body())
            self.wait("review")
        self.assertEqual(len(prompts), 4)
        self.assertIn("expression", prompts[-1]["schema"]["properties"])
        last = self.send()["jobs"][0]["attempts"][0]
        self.assertIn("+    return current + extra", last["diff"])
        self.assertEqual(last["summary"]["steps"][-1]["format"], "focus")

    def test_two_files_review_restart_recheck_and_export(self):
        (self.path / "stock.py").write_text(
            "from helper import adjust\n\ndef add_units(current, extra):\n    return current - adjust(extra)\n"
        )
        (self.path / "helper.py").write_text("def adjust(extra):\n    return extra * 2\n")
        commit(self.path, "two functions")
        self.restart(False)
        self.attach()
        body = self.body()
        change = answer("return current + adjust(extra)")
        change["edits"].append(
            dict(at="B", op="rewrite", new="def adjust(extra):\n    return extra")
        )
        with (
            prior.prior.offline([prior.DIAG, answer("return ("), change]) as prompts,
            patch.object(native_partition, "run") as worker,
        ):
            self.send(body)
            review = self.wait("review")
            self.assertFalse(worker.called)
        self.assertIn("B:2*", prompts[-1]["context"])
        self.assertNotIn("tests/", json.dumps(prompts))
        document = self.send()["jobs"][0]
        self.assertNotIn("response", json.dumps(document))
        self.assertEqual(document["attempts"][0]["summary"]["errors"], ["compile_error"])
        self.send(dict(review, action="bundle"), status=409)
        self.restart()
        job = self.service.history()[0][body["id"]]
        self.assertEqual(set(self.service._candidate(job)), {"stock.py", "helper.py"})
        with patch("aetheros.workbench.atomic_edit.from_diff", return_value=({}, {}, "")):
            with self.assertRaises(ApprovalError):
                self.service._candidate(job)
        for k, v in (("sites", {"A": job["citation"]}), ("issue", "drift"), ("round", 2)):
            with self.assertRaises(ApprovalError):
                self.service._candidate(dict(job, **{k: v}))
        self.operate(review, "test", "passed")
        self.operate(review, "accept", "verified")
        result = self.send(dict(review, action="bundle"))["package"]
        self.assertEqual(set(result["files"]), {"stock.py", "helper.py"})
        self.assertTrue(result["proposal"]["policy"].startswith("R5-01"))
        self.assertIn("return extra * 2", (self.path / "helper.py").read_text())
