"""No Docker or model required for protocol and evidence regression tests."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from scripts import aetheros_intervention as agent
from scripts import aetheros_intervention_score as score
from scripts import aetheros_semantic_session as session
from scripts.aetheros_unified import Session
from test_r56_semantic import fixture


class InterventionTests(unittest.TestCase):
    def setUp(self):
        self.data, self.repo = fixture()
        self.hit = self.data["evidence"]["location"]["probes"][0]
        self.ticket = session.engine.parse(self.data["ticket"])
        self.sources, self.profile, self.points = agent.base.analyze(
            self.repo, self.ticket, self.hit
        )
        self.group = self.data["evidence"]["attempts"][0]["selected"]
        self.parent = self.hit["observations"]

    def option(self, i):
        part = self.group[i]
        proposal = agent.base.compile_group(self.repo, self.hit, self.sources, self.profile, [part])
        return SimpleNamespace(
            public=lambda: part, proposal=proposal, syntax=agent.search.fragments.identity(proposal)
        )

    def run_arm(self, menu, ask, observations):
        self.calls = []

        def trace(code, driver, inputs):
            self.calls.append(code)
            if len(self.calls) == 1:
                return None
            return observations[len(self.calls) - 2]

        with patch.object(agent.search.fragments, "catalog", return_value=menu):
            return asyncio.run(agent.solve(self.repo, self.ticket, self.hit, ask, trace))

    def test_stop_at_first_rule_pass(self):
        expected = [dict(o, value=e) for o, e in zip(self.parent, self.ticket.expected)]
        rows, p, info = self.run_arm([self.option(0)], object(), [expected])
        self.assertFalse(rows)
        self.assertIsNotNone(p)
        self.assertEqual(len(info["probes"]), 1)

    def test_stop_on_partial_trace(self):
        rows, p, info = self.run_arm([self.option(0)], object(), [None])
        self.assertFalse(rows)
        self.assertIsNone(p)
        self.assertEqual(info["probes"][0]["error"], "incomplete_execution")

    def test_exclude_same_intervention(self):
        async def ask(prompt):
            self.assertIn("Excluded change", prompt["context"])
            self.assertIn("ineffective_output", prompt["context"])
            return (
                dict.fromkeys(["fix", "other", "third", "guard"], self.group[0])
                | dict(mode="single"),
                None,
                {},
            )

        rows, p, info = self.run_arm([self.option(0)], ask, [self.parent])
        self.assertIsNone(p)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(rows[0]["rejections"], [["policy", "excluded_ast"]] * 4)

    def test_second_hypothesis_starts_from_original(self):
        async def ask(prompt):
            return (
                dict(
                    fix=self.group[0],
                    other=self.group[1],
                    third=self.group[0],
                    guard=self.group[0],
                    mode="single",
                ),
                None,
                {},
            )

        rows, p, info = self.run_arm([self.option(0)], ask, [self.parent, self.parent])
        self.assertTrue(rows[0]["executed"])
        self.assertEqual(rows[0]["selected"], [self.group[1]])
        self.assertEqual(
            self.calls[2], agent.ctx.bundle(self.repo, self.hit, self.option(1).proposal["code"])
        )
        self.assertIsNone(p)

    def test_pair_composition(self):
        async def ask(prompt):
            return (
                dict(
                    fix=self.group[0],
                    other=self.group[1],
                    third=self.group[0],
                    guard=self.group[0],
                    mode="pair",
                ),
                None,
                {},
            )

        expected = [dict(o, value=e) for o, e in zip(self.parent, self.ticket.expected)]
        rows, p, _ = self.run_arm([], ask, [expected])
        self.assertEqual(p["diff"], self.data["patch"])
        self.assertEqual(len(rows), 1)

    def test_rule_cap(self):
        rows, p, info = self.run_arm(
            [self.option(i) for i in [0, 1, 0]], None, [self.parent, self.parent]
        )
        self.assertEqual(len(info["probes"]), 2)
        self.assertFalse(rows)
        self.assertIsNone(p)

    def test_discard_changed_baseline(self):
        obs = [dict(value=["value", [["value", 9], ["untrusted"]]])]
        self.assertEqual(
            agent.dynamics("", "return x", [[1]], [dict(value=["value", 8])], lambda *_: obs), []
        )

    def test_normalize_model_condition(self):
        p = dict(at="A:2", expr="if n > 3")
        self.assertEqual(agent.normalize(p, {"A:2": {"kind": "If"}})["expr"], "n > 3")
        p["expr"] = "if n > 3: return False"
        self.assertEqual(agent.normalize(p, {"A:2": {"kind": "If"}}), p)

    def test_conflicting_flags(self):
        for cfg in [dict(semantic=True, selection=True), dict(semantic=False)]:
            with self.assertRaises(ValueError):
                Session.prepare(SimpleNamespace(cfg=dict(cfg, intervention=True)))

    def test_budget_rejects_rule_with_model_turn(self):
        with self.assertRaises(ValueError):
            score.audit(dict(rows=[{}], info={}), self.hit, "rules")

    def test_missing_location_cannot_claim_patch(self):
        with self.assertRaises(ValueError):
            score.audit(dict(rows=[], info={}, calls=[], diff="patch"), None, "model")

    def test_refine_excludes_both_previous_edits(self):
        from scripts import aetheros_intervention_refine as refine

        async def ask(prompt):
            if "alternative" in prompt["schema"]["properties"]:
                self.assertIn("Failed trials", prompt["context"])
                return (
                    dict(
                        fix=self.group[0],
                        alternative=self.group[1],
                        guard=self.group[0],
                        mode="single",
                    ),
                    None,
                    {},
                )
            return (
                dict(
                    fix=self.group[1],
                    other=self.group[0],
                    third=self.group[0],
                    guard=self.group[0],
                    mode="single",
                ),
                None,
                {},
            )

        with patch.object(agent.search.fragments, "catalog", return_value=[self.option(0)]):
            rows, p, info = asyncio.run(
                refine.solve(self.repo, self.ticket, self.hit, ask, lambda *_: self.parent)
            )
        self.assertIsNone(p)
        self.assertEqual(rows[-1]["rejections"], [["policy", "excluded_ast"]] * 3)
        self.assertEqual(len(rows), 2)

    def test_diagnostic_rejects_loops(self):
        import ast
        from scripts.aetheros_branch_probe import force

        fn = ast.parse("def f(a):\n    while a: break").body[0]
        with self.assertRaises(ValueError):
            force(fn.body[0], fn, True)

    def test_diagnostic_preserves_test_and_original(self):
        import ast
        from scripts.aetheros_branch_probe import force

        fn = ast.parse("def f(a):\n    if a(): return 4").body[0]
        original = ast.dump(fn)
        for value, expr in [(True, "a() or True"), (False, "a() and False")]:
            self.assertIn(expr, force(fn.body[0], fn, value))
            self.assertEqual(ast.dump(fn), original)

    def test_ui_separates_diagnostic_and_credit(self):
        from scripts.aetheros_unified import intervention_notes

        facts = dict(samples=[[], [[1]]], probes=[], branch_diagnosis=dict(status="mixed", runs=[]))
        notes = " ".join(
            intervention_notes(dict(evidence=facts, origin="rule", requests=0, executions=0))
        )
        self.assertIn("规则", notes)
        self.assertIn("不交付", notes)
        self.assertIn("1 个公开输入", notes)

    def test_recompose_real_pair_from_two_verified_turns(self):
        data = score.read(score.EV / "carry.json")
        prior = data["evidence"]
        evidence, diff = asyncio.run(
            session.repair(
                self.repo,
                self.ticket,
                data["summary"]["diagnosis"]["confirmed"],
                prior,
                intervention=True,
                refine=True,
            )
        )
        self.assertEqual(diff, data["patch"])
        self.assertEqual(evidence["attempts"][1]["retained"], "B:2")
        self.assertEqual(evidence["attempts"][0]["error"], "wrong_result")
        self.assertIsNone(evidence["attempts"][1]["error"])
        prior["attempts"][1]["turn"]["response"] = "{}"
        with self.assertRaises(ValueError):
            asyncio.run(
                session.repair(
                    self.repo,
                    self.ticket,
                    data["summary"]["diagnosis"]["confirmed"],
                    prior,
                    intervention=True,
                    refine=True,
                )
            )


class PairedAuditTests(unittest.TestCase):
    def setUp(self):
        self.data = score.read(score.EV / "batch.json")
        self.tasks = self.data["scopes"]["primary"]["tasks"]
        self.hits = score.st.locations("primary")

    def test_changed_token_accounting(self):
        record = self.tasks["F02"]["model"]
        record["rows"][0]["turn"]["usage"]["total_tokens"] += 1
        with self.assertRaises(ValueError):
            score.audit(record, self.hits["F02"], "model")

    def test_no_continuing_after_pass(self):
        record = self.tasks["F01"]["rules"]
        record["info"]["probes"] *= 2
        with self.assertRaises(ValueError):
            score.audit(record, self.hits["F01"], "rules")

    def test_extra_unrecorded_probe(self):
        record = self.tasks["F01"]["model"]
        record["calls"].append(record["calls"][0])
        with self.assertRaises(ValueError):
            score.audit(record, self.hits["F01"], "model")

    def test_mutated_common_trace(self):
        self.tasks["F01"]["model"]["info"]["samples"].clear()
        with self.assertRaises(ValueError):
            score.recount(self.data, {})

    def test_no_diagnostic_patch(self):
        from collections import Counter

        data = score.read(score.EV / "branches.json")
        self.assertEqual(len(data["cases"]), 40)
        counts = Counter()
        for case in data["cases"].values():
            r = case["report"]
            self.assertNotIn("diff", r)
            counts[r["status"]] += 1
            if "runs" in r:
                self.assertEqual([s["force"] for s in r["runs"]], [False, True])
                self.assertEqual(len(case["calls"]), 3)
        self.assertEqual(dict(counts), data["totals"])
