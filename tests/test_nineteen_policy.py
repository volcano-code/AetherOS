"""Fixed model/encoder/sandbox responses. Exercise both real entry points and approval state."""

import asyncio
import json
from contextlib import asynccontextmanager, contextmanager
from copy import deepcopy
from unittest import TestCase, mock
from uuid import uuid4

import test_local_projects as projects
import test_sixteen as fixtures

from aetheros.approvals import ApprovalError
from aetheros.history import eighteen, nineteen
from aetheros.history.admit_runner import fingerprint
from aetheros.workbench import (
    auto_jobs,
    linked_jobs,
    local_execution,
    long_agent,
    statement_edit,
)
from aetheros.workbench.local_jobs import LocalJobs, public

INVOICE = [dict(args=[2], actual=-2, expected=8)]
STOCK = {"stock.py": b"def add_units(current, extra):\n    return current - extra\n"}
QUANTITY = [dict(args=[3, 2], actual=1, expected=5)]
DIAG = dict(tool="inspect_branch")
BOTH = dict(strategy="producer", edits=fixtures.EDITS)
ONE = dict(strategy="condition", edits=fixtures.EDITS[:1])
SAME = dict(strategy="transform", edits=[dict(at="A:2", new="return (amount + cost(amount))")])
BAD = dict(strategy="guard", edits=[dict(at="A:2", new="return missing_name")])
FIX = dict(strategy="transform", edits=[dict(at="A:2", new="return current + extra")])
SCENARIOS = {
    "alias": (fixtures.FILES, "invoice amount", INVOICE, [dict(tool="inspect_callee"), BOTH]),
    "static": (STOCK, "add_units", [], [DIAG, FIX]),
    "duplicate": (fixtures.FILES, "invoice amount", INVOICE, [DIAG, ONE, SAME, BOTH]),
    "correction": (STOCK, "add_units", QUANTITY, [DIAG, BAD, FIX]),
    "fallback": (STOCK, "add_units", QUANTITY, [DIAG, None, None, None]),
    "no_location": (STOCK, "xyzabc", QUANTITY, []),
    "inconsistent": (STOCK, "add_units", [dict(args=[3, 2], actual=99, expected=5)], []),
}


def trace(text, driver, rows):
    # A bounded fixture, not an interpreter for input source.
    if "invoice" in text:
        value = 8 if "* 3" in text else 6 if "+" in text else -2
    else:
        value = 5 if "current + extra" in text else 1
    return [dict(value=["value", value], events=[[2, "line", ""]]) for _ in rows]


@contextmanager
def offline(replies):
    """Replace only I/O. Both adapters still construct and verify real transport payloads."""
    client = long_agent.transport(eighteen.MODEL)
    prompts = []

    @asynccontextmanager
    async def session(arm):
        async def complete(prompt):
            answer = replies[len(prompts)]
            prompts.append(prompt)
            raw = dict(
                manifest=eighteen.MODEL.pin,
                version="1.2.3",
                elapsed_ns=1000,
                response=dict(
                    model=eighteen.MODEL.name,
                    done=True,
                    done_reason="length" if answer is None else "stop",
                    message=dict(role="assistant", content=json.dumps(answer)),
                    prompt_eval_count=33,
                    eval_count=14,
                ),
            )
            return client.inspect(raw, prompt, "1.2.3", 2, arm)

        yield complete, dict(arm=arm, version="1.2.3", removed=True, exited=True)

    client.session = session
    with (
        mock.patch.object(long_agent, "transport", return_value=client),
        mock.patch.object(long_agent.call_search.bge, "_run", fixtures.fake_encoder),
        mock.patch.object(long_agent.ctx, "spectrum", trace),
        mock.patch.object(local_execution, "read", lambda *_: []),
    ):
        yield prompts


def exercise(name):
    files, issue, examples, replies = SCENARIOS[name]
    repo = fixtures.snapshot(files)
    ticket = auto_jobs.ticket(issue, json.dumps(examples))
    job = dict(
        issue=issue,
        statement=True,
        linked=True,
        auto=True,
        round=1,
        model="q8",
        examples=json.dumps(examples),
        id="e" * 32,
        citation=dict(symbol="自主定位"),
        attempts=[],
    )
    with offline(replies) as ui_prompts:
        linked_jobs.generate(job, repo, (eighteen.MODEL, None))
    with offline(replies) as eval_prompts:
        audit, changes = asyncio.run(nineteen.evaluate(repo, ticket, eighteen.MODEL))
    return repo, job, audit, changes, ui_prompts, eval_prompts


class Parity(TestCase):
    def test_identical_decisions_from_workbench_and_evaluation(self):
        for name in SCENARIOS:
            with self.subTest(name=name):
                repo, job, audit, changes, ui_prompts, eval_prompts = exercise(name)
                self.assertEqual(ui_prompts, eval_prompts)
                self.assertEqual(len(ui_prompts), len(SCENARIOS[name][-1]))
                agent = audit["arms"]["agent"]
                attempt = job["attempts"][0]
                summary = attempt["summary"]
                self.assertEqual(summary["decision"], agent["decision"])
                self.assertEqual(summary["status"], agent["status"])
                self.assertEqual(summary["errors"], [r["error"] for r in agent["rejected"]])
                self.assertEqual(job.get("sites"), agent.get("sites"))
                self.assertEqual(attempt.get("code"), changes["agent"])
                self.assertEqual(job["status"], "review" if changes["agent"] else "invalid")
                self.assertEqual(summary["decision"]["policy"], "R4-19")
                self.assertEqual(
                    summary["decision"]["prompts"], [fingerprint(p) for p in ui_prompts]
                )
                if changes["agent"]:
                    _, diff = statement_edit.render(repo, agent["sites"], changes["agent"])
                    self.assertEqual(attempt["diff"], diff)
                    self.assertEqual(summary["decision"]["patch"], fingerprint(diff))
                for arm in ("pure", "rules"):
                    self.assertFalse(audit["arms"][arm]["turns"])
                control = audit["arms"]["rules"]["decision"]
                self.assertEqual(control["location_sha256"], agent["decision"]["location_sha256"])
                if name == "alias":
                    self.assertNotEqual(control["tool_sha256"], agent["decision"]["tool_sha256"])
                self.assertNotIn("events", public(job)["attempts"][0])
                self.assertNotIn("missing_name", str(public(job)))

    def test_alias_never_changes_retrieval_and_is_visible_to_both_prompts(self):
        _, _, audit, _, _, prompts = exercise("alias")
        self.assertTrue(all("call name cost(...)" in p["context"] for p in prompts))
        self.assertTrue(audit["arms"]["agent"]["alias_grounded"])
        self.assertEqual(audit["location"]["search"]["order"][0], 0)
        self.assertEqual(audit["arms"]["agent"]["decision"]["counts"]["model_executions"], 1)

    def test_no_samples_do_not_create_an_execution_or_verified_patch(self):
        _, _, audit, _, _, _ = exercise("static")
        decision = audit["arms"]["agent"]["decision"]
        self.assertEqual(
            decision["counts"], dict(diagnostics=1, edits=1, model_executions=0, rule_executions=0)
        )
        self.assertEqual(decision["status"], "unverified")
        self.assertEqual(audit["arms"]["rules"]["runs"], 0)

    def test_duplicate_ast_and_static_failures_do_not_consume_execution_budget(self):
        _, _, audit, _, _, prompts = exercise("duplicate")
        decision = audit["arms"]["agent"]["decision"]
        self.assertEqual(
            decision["counts"], dict(diagnostics=1, edits=3, model_executions=2, rule_executions=0)
        )
        self.assertEqual(decision["errors"], ["wrong_result", "duplicate_ast"])
        self.assertIn("Repeated failure", prompts[-1]["context"])
        self.assertIn('["value", 6]', prompts[2]["context"])
        _, _, audit, _, _, _ = exercise("correction")
        self.assertEqual(audit["arms"]["agent"]["decision"]["errors"], ["unknown_name"])

    def test_truncation_then_rule_recovery_never_credited_to_model(self):
        _, _, audit, _, _, _ = exercise("fallback")
        decision = audit["arms"]["agent"]["decision"]
        self.assertEqual(decision["errors"], ["output_truncated"] * 3)
        self.assertEqual(decision["origin"], "grammar")
        self.assertEqual(decision["counts"]["model_executions"], 0)
        self.assertGreater(decision["counts"]["rule_executions"], 0)
        self.assertLessEqual(decision["counts"]["rule_executions"], 6)

    def test_unlocated_never_loads_a_model(self):
        with mock.patch.object(
            long_agent, "transport", side_effect=AssertionError("unneeded model")
        ):
            repo = fixtures.snapshot(STOCK)
            ticket = auto_jobs.ticket("xyzabc", "[]")
            audit, _ = asyncio.run(nineteen.evaluate(repo, ticket, eighteen.MODEL))
            self.assertEqual(audit["arms"]["agent"]["status"], "not_located")

    def test_interrupted_sandbox_execution_counts_once_per_arm_and_never_passes(self):
        repo = fixtures.snapshot(STOCK)
        ticket = auto_jobs.ticket("add_units", json.dumps(QUANTITY))

        def interrupted(text, driver, rows):
            if "current - extra" in text:
                return trace(text, driver, rows)
            return None

        with (
            offline([None, FIX, None, None]),
            mock.patch.object(long_agent.ctx, "spectrum", interrupted),
        ):
            audit, changes = asyncio.run(nineteen.evaluate(repo, ticket, eighteen.MODEL))
        for arm, record in audit["arms"].items():
            self.assertIsNone(changes[arm])
            self.assertEqual(record["status"], "no_pass")
            trials = [e for e in record["events"] if e["executed"]]
            self.assertTrue(trials)
            self.assertEqual(len(trials), record["runs"])
            self.assertEqual({e["error"] for e in trials}, {"incomplete_execution"})
        agent = audit["arms"]["agent"]
        self.assertEqual(agent["events"][0]["error"], "output_truncated")
        self.assertEqual(agent["decision"]["counts"]["model_executions"], 1)
        self.assertEqual(agent["decision"]["counts"]["edits"], 3)


class Approval(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send
    wait = projects.LocalProjects.wait

    def test_statement_defaults_restart_stale_binding_and_no_auto_test(self):
        body = dict(
            action="statement",
            issue="add_units",
            model="q8",
            repo=self.repo.key,
            examples=json.dumps(QUANTITY),
            id=uuid4().hex,
        )
        with (
            offline([DIAG, FIX]),
            mock.patch.object(
                type(self.repo), "search", side_effect=AssertionError("manual lookup")
            ),
            mock.patch.object(
                local_execution, "run_tests", side_effect=[projects.result(1), projects.result()]
            ) as run,
        ):
            self.assertEqual(self.send()["statement_policy"]["version"], "R4-19")
            self.send(body)
            review = self.wait("review")
            original = self.service.history()[0][body["id"]]
            self.assertEqual(original["policy"], "R4-19")
            self.assertEqual(len(original["attempts"][0]["events"]), 2)
            self.assertNotIn("events", self.send()["jobs"][0]["attempts"][0])
            self.send(body, status=409)
            self.app.projects = self.service = LocalJobs(self.queue, [self.path])
            self.assertEqual(self.wait("review"), review)
            self.send(dict(review, action="test", binding="expired"), status=409)
            for name in ("decision", "policy", "receipt", "events"):
                altered = deepcopy(original)
                if name == "policy":
                    altered["policy"] = "older"
                elif name == "decision":
                    altered["attempts"][0]["summary"]["decision"]["counts"]["edits"] += 1
                elif name == "events":
                    altered["attempts"][0]["events"].pop()
                else:
                    altered["attempts"][0]["receipt"] = "changed"
                with self.assertRaises(ApprovalError):
                    linked_jobs.candidate(self.repo, altered)
            self.assertFalse(run.called)
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.send(dict(review, action="test"), status=409)
            self.assertEqual(run.call_count, 2)
            self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_duplicate_example_fields_rejected_at_public_boundary(self):
        raw = '[{"args":[1],"args":[2],"expected":3}]'
        with self.assertRaises(ApprovalError):
            auto_jobs.ticket("add_units", raw)
