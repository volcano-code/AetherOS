"""Local-only R4-18 tests. The paired fixtures are synthetic and never published as model results."""

import asyncio
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from uuid import uuid4

import test_sixteen as fixtures
import test_seventeen as earlier
from aetheros.approvals import ApprovalError
from aetheros.history import eighteen as trial, eighteen_score as judge
from aetheros.workbench import statement_edit as edit, revision_agent as agent, linked_jobs
from scripts import aetheros_eighteen as cli


class StatementTests(TestCase):
    def test_multiline_return_replaced_as_a_unit(self):
        src = "def total(n):\n    return (\n        n + 1\n    )\n"
        repo, sites = earlier.site(src)
        self.assertEqual(edit.ranges(src), {"2": (2, 4)})
        changes = edit.apply(repo, sites, [dict(at="A:2", new="return n + 2")])
        modules, _ = edit.render(repo, sites, changes)
        self.assertEqual(modules["sample.py"], b"def total(n):\n    return n + 2\n")
        for pos in ("A:3", "A:4", "A:1", "A:2-3"):
            with self.assertRaisesRegex(ValueError, "invalid_anchor"):
                edit.apply(repo, sites, [dict(at=pos, new="return 0")])

    def test_no_partial_siblings_and_no_nested_def(self):
        code = "def f(n):\n    'doc'\n    def inner(x):\n        return x\n    a=1; b=2\n    return n\n"
        self.assertEqual(edit.ranges(code), {"6": (6, 6)})

    def test_header_only_and_nested_edit(self):
        repo, sites = earlier.site("def f(n):\n    if n > 2:\n        return n\n    return 0\n")
        edits = [dict(at="A:2", new="if n >= 2:"), dict(at="A:3", new="return n + 1")]
        changes = edit.apply(repo, sites, edits)
        edit.render(repo, sites, changes)
        self.assertIn("if n >= 2:\n        return n + 1", changes["A"])
        edits[0]["new"] = "if n >= 2:\n    return n"
        with self.assertRaisesRegex(ValueError, "overlapping_edits"):
            edit.apply(repo, sites, edits)
        with self.assertRaisesRegex(ValueError, "incomplete_block"):
            edit.apply(repo, sites, [dict(at="A:2", new="while n >= 2:")])

    def test_large_dictionary_exception_is_local_and_numeric(self):
        code = "def stats(n, t):\n    return {'item': n, 'timestamp': t, 'valid': True}\n"
        repo, sites = earlier.site(code)
        scaled = code.strip().replace(": t,", ": int(t * 1000),")
        edit.render(repo, sites, {"A": scaled})
        for altered in (
            scaled.replace("timestamp", "other"),
            scaled.replace("t *", "n *"),
            scaled.replace("1000", "0"),
            scaled.replace("int(", "print("),
            scaled.replace("True", "False"),
            scaled.replace("t *", "t +"),
        ):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                edit.render(repo, sites, {"A": altered})

    def test_effect_rejection_keeps_primary_diagnostic(self):
        repo, sites = earlier.site("def read(fp):\n    with fp:\n        return fp.read()\n")
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            edit.render(repo, sites, {"A": "def read(fp):\n    with fp:\n        return 0"})


class RevisionTests(TestCase):
    setUp = fixtures.LinkedTests.setUp
    trace = staticmethod(earlier.Feedback.trace)

    def test_alias_grounding_only_after_location(self):
        hit = agent.prior.ctx.options(self.repo, agent.prior.call_search.graph(self.repo), 0)
        before = self.ticket.issue
        enriched = linked_jobs.grounded_revision.ground(self.ticket, hit)
        self.assertIn("call name cost(...)", enriched.issue)
        self.assertIn("fee is the definition", enriched.issue)
        self.assertEqual(self.ticket.issue, before)
        self.assertEqual(enriched.inputs, self.ticket.inputs)
        self.assertIs(linked_jobs.grounded_revision.ground(self.ticket, {}), self.ticket)
        self.assertIs(
            linked_jobs.grounded_revision.ground(self.ticket, dict(hit, edge=dict(name="fee"))),
            self.ticket,
        )

    def run_repairs(self, second):
        prompts = []
        replies = iter(
            [
                dict(tool="inspect_callee"),
                dict(strategy="condition", edits=fixtures.EDITS[:1]),
                dict(strategy="transform", edits=second),
                dict(strategy="producer", edits=fixtures.EDITS),
            ]
        )

        async def ask(prompt):
            prompts.append(prompt)
            answer = next(replies)
            from aetheros.history.ten_model import validate

            validate(prompt["schema"], answer)
            return answer, None, {}

        location = agent.prior.ctx.locate(self.repo, self.ticket, fixtures.fake_encoder, self.trace)
        audit, changes = asyncio.run(
            agent.solve(self.repo, self.ticket, location, ask, self.trace, lambda *_: [])
        )
        self.assertEqual(set(changes), {"A", "B"})
        self.assertEqual(audit["status"], "public_pass")
        self.assertTrue(audit["rejected"][1]["repeated"])
        self.assertEqual(audit["rejected"][0]["executed_lines"], [2])
        self.assertIn("Repeated failure", prompts[-1]["context"])
        self.assertIn('["value", 6]', prompts[2]["context"])
        self.assertNotIn("transform", prompts[-1]["schema"]["properties"]["strategy"]["enum"])
        self.assertNotIn("condition", prompts[2]["schema"]["properties"]["strategy"]["enum"])
        return audit

    def test_duplicate_ast_costs_no_extra_execution(self):
        audit = self.run_repairs([dict(at="A:2", new="return (amount + cost(amount))")])
        self.assertEqual(audit["rejected"][1]["error"], "duplicate_ast")
        self.assertEqual(audit["runs"], 2)

    def test_same_failure_after_different_execution(self):
        audit = self.run_repairs([dict(at="A:2", new="return cost(amount) + amount")])
        self.assertEqual(audit["rejected"][1]["error"], "wrong_result")
        self.assertEqual(audit["runs"], 3)


class Workflow(TestCase):
    setUp = fixtures.ReviewTests.setUp
    send = fixtures.ReviewTests.send
    wait = fixtures.ReviewTests.wait

    def test_statement_mode_reapproval_and_redaction(self):
        (repo,) = self.service.repos.values()
        cite = repo.index[0][0]
        changes = {"A": agent.prior.coedit.source(repo, cite).replace(" - ", " + ")}
        audit = dict(
            sites={"A": cite},
            attempts=[],
            turns=[],
            rejected=[
                dict(
                    error="wrong_result",
                    strategy="condition",
                    repeated=False,
                    failed_rows=[0],
                    avoid=["private code"],
                )
            ],
            status="public_pass",
        )
        req = dict(
            action="statement",
            id=uuid4().hex,
            model="q8",
            repo=repo.key,
            issue="stock",
            examples="[]",
        )
        response = (dict(probes=[{}], search={}), audit, changes)
        with (
            mock.patch.object(linked_jobs.grounded_revision, "generate", return_value=response),
            mock.patch.object(
                agent.prior.autopilot.engine,
                "run_tests",
                side_effect=[fixtures.projects.result(1), fixtures.projects.result()],
            ) as tests,
        ):
            self.send(req)
            review = self.wait("review")
            self.assertFalse(tests.called)
            job = self.service.history()[0][req["id"]]
            self.assertNotIn("private code", str(self.send()["jobs"]))
            self.assertEqual(job["attempts"][0]["summary"]["revisions"][0]["failed"], 1)
            with self.assertRaises(ApprovalError):
                linked_jobs.candidate(repo, dict(job, statement=False, extended=True))
            self.send(dict(review, action="test"))
            self.wait("passed")


class PairTests(TestCase):
    def setUp(self):
        self.model = trial.agent.models.Profile("coder", "qwen2.5-coder:7b", "a" * 64)
        loc = dict(choice=None, search=dict(encoder=dict(cosines=[1], elapsed_ms=1)))
        record = dict(audit=dict(location=loc, arms=dict(rules=dict(status="not_located"))))
        self.left = dict(
            profile=asdict(trial.MODEL),
            session=dict(version="1"),
            plan="same",
            records={k: deepcopy(record) for k in trial.CASES},
        )
        self.right = deepcopy(self.left)
        self.right["profile"] = asdict(self.model)

    @staticmethod
    def report(batch, success):
        return dict(
            seal=trial.fingerprint(batch),
            summary={},
            grades={
                k: dict(arms=dict(agent=dict(status="passed" if k in success else "no_pass")))
                for k in trial.CASES
            },
        )

    def compare(self):
        return judge.compare(
            self.left,
            self.right,
            self.report(self.left, {"E01", "E02"}),
            self.report(self.right, {"E02", "E03", "E04"}),
        )

    def test_same_conditions_ignore_only_incidental_timing(self):
        enc = self.right["records"]["E01"]["audit"]["location"]["search"]["encoder"]
        enc["elapsed_ms"] = 31
        result = self.compare()
        self.assertEqual(result["both"], ["E02"])
        self.assertEqual(result["coder_delta_pp"], 8.33)
        enc["cosines"] = [9]
        with self.assertRaises(ValueError):
            self.compare()

    def test_no_weight_substitution(self):
        self.right["profile"]["pin"] = trial.MODEL.pin
        with self.assertRaises(ValueError):
            self.compare()
        with self.assertRaises(ValueError):
            cli.profiles(None)
        with mock.patch.object(cli.local_deployment, "load", return_value=(trial.MODEL, None)):
            with self.assertRaises(ValueError):
                cli.profiles(Path("fixture"))

    def test_pair_sealed_before_grading(self):
        events = []
        models = [(trial.MODEL, None), (self.model, None)]

        async def run(roots, plan, ledger, profile, root):
            events.append("run " + profile.arm)
            return self.left if profile.arm == "q8" else self.right

        async def score(roots, plan, batch, profile):
            events.append("grade " + profile.arm)
            return self.report(batch, set())

        with (
            TemporaryDirectory() as tmp,
            mock.patch.object(trial, "admit", return_value={}),
            mock.patch.object(trial, "run", side_effect=run),
            mock.patch.object(judge, "score", side_effect=score),
        ):
            asyncio.run(cli.run_batch({}, {}, Path(tmp) / "pair", models))
        self.assertEqual(events, ["run q8", "run coder", "grade q8", "grade coder"])
