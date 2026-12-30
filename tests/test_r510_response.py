"""Exercise public execution, bounded recovery and the paired audit without model calls."""

import asyncio
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from aetheros.workbench.autopilot import Ticket
from aetheros.workbench.edit_policy import EditError
from scripts import aetheros_response as policy, aetheros_response_score as score
from scripts import aetheros_unified as ui, aetheros_semantic_session as session
from test_r510_triage import fixture, result
from test_r56_semantic import fixture as two_files


class ResponseTests(TestCase):
    def setUp(self):
        self.repo = fixture()
        self.ticket = Ticket("add the step", [[4, 2], [7, 0]], [["value", 6], ["value", 7]], [])
        self.hit = dict(sites={"A": self.repo.index[0][0]}, observations=result(2))
        self.sources = policy.base.atomic_edit.sources(self.repo, self.hit["sites"])
        self.prompts = []

    def simulate(self, answers, outputs, rules=None):
        replies = iter(answers)
        executions = iter(outputs)

        async def ask(prompt):
            self.prompts.append(prompt)
            text = next(replies)
            if text is None:
                return None, "output_truncated", {}
            return dict(cause="operator", edits=[dict(at="A:2", new=text)]), None, {}

        def trace(program, driver, inputs):
            return next(executions)

        with (
            patch.object(
                policy.contrast,
                "prepare",
                return_value=dict(failed=[0], stable=[1], samples=[], diagnosis={}),
            ),
            patch.object(policy.portfolio, "rules", return_value=rules or []),
        ):
            outcome = asyncio.run(policy.solve(self.repo, self.ticket, self.hit, ask, trace))
        self.assertEqual(self.ticket.actual, [])
        return outcome

    def test_control_and_failure(self):
        self.assertEqual(policy.classify(result(2), self.ticket.expected), "reproduced")
        self.assertEqual(policy.classify(result(6), self.ticket.expected), "no_failure")
        self.assertEqual(policy.classify(result(2, 5), self.ticket.expected), "no_control")

    def test_missing_module_is_not_target(self):
        rows = result(2)
        rows[0]["value"] = ["error", "NameError"]
        self.assertEqual(policy.classify(rows, self.ticket.expected), "missing_dependency")
        self.assertEqual(policy.classify(rows[:1], self.ticket.expected), "unconfirmed")

    def test_reproduction_type_sensitive(self):
        self.assertEqual(policy.classify(result(1), [["value", True], ["value", 7]]), "reproduced")

    def test_no_private_fields(self):
        ticket = next(iter(score.read(score.EV / "tickets.json").values()))
        for key in ("actual", "path", "fixed", "symbol", "hidden"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                score.st.inputs(None, dict(ticket, **{key: "forbidden"}))

    def test_failed_patch_changes_next_turn(self):
        rows, p, info = self.simulate(["return x*step", "return x+step"], [result(8, 0), result(6)])
        self.assertEqual([q["stage"] for q in self.prompts], ["edit", "correct"])
        self.assertIn('"regression":[1]', self.prompts[1]["context"])
        self.assertIn('"input":[7,0]', self.prompts[1]["context"])
        self.assertEqual(info["choice"], 1)
        self.assertIn("return x+step", p["diff"])
        self.assertTrue(all(r["executed"] for r in rows))

    def test_repeated_ast_never_executes_twice(self):
        rows, p, info = self.simulate(["return x*step", "return (x * step)"], [result(8, 0)])
        self.assertIsNone(p)
        self.assertEqual(len(info["attempts"]), 1)
        self.assertIn(["policy", "duplicate_ast"], rows[1]["rejected"])

    def test_denied_call_revised(self):
        rows, p, info = self.simulate(["return open(x)", "return x+step"], [result(6)])
        self.assertTrue(rows[0]["rejected"])
        self.assertIn(rows[0]["rejected"][0][1], self.prompts[1]["context"])
        self.assertEqual(info["attempts"][0]["round"], 2)
        self.assertTrue(p)

    def test_syntax_recovery(self):
        rows, p, _ = self.simulate(["return (", "return x+step"], [result(6)])
        self.assertFalse(rows[0]["executed"])
        self.assertTrue(p)

    def test_missing_receipt_blocks_retry(self):
        rows, p, info = self.simulate(["return x+step"], [None])
        self.assertIsNone(p)
        self.assertEqual(len(rows), 1)
        self.assertEqual(info["attempts"][0]["error"], "incomplete_execution")

    def test_reply_limit(self):
        rows, p, info = self.simulate([None, None], [])
        self.assertEqual(len(rows), 2)
        self.assertFalse(info["attempts"])
        self.assertIsNone(p)
        self.assertIn("output_truncated", self.prompts[1]["context"])

    def test_rule_pass_prevents_inference(self):
        parts = [dict(at="A:2", new="return x+step")]
        p = policy.compile_edits(self.repo, self.hit, self.sources, parts)
        rows, chosen, info = self.simulate([], [result(6)], [(p, parts)])
        self.assertEqual(rows, [])
        self.assertEqual(chosen, p)
        self.assertEqual(info["attempts"][0]["origin"], "rules")

    def test_bad_anchor_and_overlapping_edits(self):
        for parts in [[], [dict(at="B:2", new="return x")], [dict(at="A:2", new="return x")] * 2]:
            with self.assertRaises(EditError):
                policy.compile_edits(self.repo, self.hit, self.sources, parts)

    def test_multiple_files_one_patch(self):
        data, repo = two_files()
        hit = data["evidence"]["location"]["probes"][0]
        sources = policy.base.atomic_edit.sources(repo, hit["sites"])
        edits = [
            dict(at="A:2", new="return change(value,step,2) + 1"),
            dict(at="B:2", new="return a+b*scale"),
        ]
        self.assertEqual(len(policy.compile_edits(repo, hit, sources, edits)["modules"]), 2)

    def test_audit_turn_sequence(self):
        rows, _, info = self.simulate(["return x*step", "return x+step"], [result(8, 0), result(6)])
        case = dict(rows=rows, arms=dict(rules=dict(attempts=[]), hybrid=info))
        score.validate_turns(case)
        for key in ("executed", "selected"):
            bad = deepcopy(case)
            bad["rows"][0][key] = False
            with self.assertRaises(ValueError):
                score.validate_turns(bad)

    def test_product_flags(self):
        self.assertEqual(ui.delivery_version(dict(feedback_repair=True, portfolio=True)), "R5-10")
        with self.assertRaises(ValueError):
            asyncio.run(
                session.repair(
                    self.repo,
                    self.ticket,
                    None,
                    feedback_repair=True,
                    portfolio=True,
                    portfolio_retry=True,
                )
            )


class AttributionTests(TestCase):
    def test_repo_sensitivity(self):
        from scripts.aetheros_response_report import sensitivity

        data = [("a", False, True), ("a", False, True), ("b", True, False), ("c", False, False)]
        groups, wins, losses, p = sensitivity(data)
        self.assertEqual((wins, losses, p), (1, 1, 1.0))
        self.assertEqual(groups[0][-1], -0.5)
        self.assertAlmostEqual(groups[1][-1], 2 / 3)
        self.assertIsNone(sensitivity(data[:2])[0][0][-1])

    def test_duplicate_proposal_is_not_execution(self):
        from scripts.aetheros_response_report import rounds

        row = dict(answer=dict(edits=[dict(at="A:2", new="return x")]), executed=False)
        count = rounds(dict(rows=[row, row], arms=dict(hybrid=dict(choice=None))))
        self.assertEqual((count["retried"], count["revised"], count["identical"]), (1, 0, 1))
        self.assertEqual(count["rescued"], 0)

    def test_recovery_after_rejection_is_separate(self):
        from scripts.aetheros_response_report import rounds

        bad = dict(answer=None, executed=False)
        good = dict(answer=dict(edits=[dict(at="A:2", new="return a")]), executed=True)
        count = rounds(
            dict(rows=[bad, good], arms=dict(hybrid=dict(choice=0, attempts=[dict(round=2)])))
        )
        self.assertEqual((count["revised"], count["rescued"], count["after_run"]), (1, 1, 0))

    def test_issue_regression_omits_parent_observations(self):
        from scripts.aetheros_response_intake import as_issue

        ticket = dict(
            issue="Subtract",
            examples=[
                dict(args=[4, 1], actual=400, expected=3),
                dict(args=[1, 1], actual_error="ValueError", expected_error="ArithmeticError"),
            ],
        )
        self.assertEqual(
            as_issue(ticket), dict(issue="Subtract\n[4, 1] -> 3\n[1, 1] -> raises ArithmeticError")
        )


class RecoveryTests(TestCase):
    def setUp(self):
        from scripts import aetheros_response_recovery as retry

        self.retry = retry
        self.repo = fixture()
        self.ticket = Ticket("add the step", [[4, 2], [7, 0]], [["value", 6], ["value", 7]], [])
        self.hit = dict(sites={"A": self.repo.index[0][0]}, observations=result(2))
        turn = dict(
            answer=dict(cause="sign", edits=[dict(at="A:2", new="return x")]),
            rejected=[["policy", "unchanged"]],
        )
        self.case = dict(
            rows=[turn, deepcopy(turn)], arms=dict(hybrid=dict(diff=None, attempts=[]))
        )

    def test_only_repeated_failed_pairs(self):
        self.assertTrue(self.retry.eligible(self.case))
        self.case["arms"]["hybrid"]["diff"] = "accepted"
        self.assertFalse(self.retry.eligible(self.case))
        self.case["arms"]["hybrid"]["diff"] = None
        self.case["rows"][1]["answer"]["edits"][0]["new"] = "return x+step"
        self.assertFalse(self.retry.eligible(self.case))

    def test_expression_turn(self):
        async def ask(prompt):
            self.assertEqual(prompt["stage"], "correct")
            self.assertNotIn("edits", prompt["schema"]["properties"])
            return dict(at="A:2", expr="x + step"), None, {}

        row, p = asyncio.run(
            self.retry.recover(
                self.repo, self.ticket, self.hit, self.case, ask, lambda *_: result(6)
            )
        )
        self.assertIsNone(row["error"])
        self.assertIn("return x + step", p[0])

    def test_disallow_replaying_earlier_ast(self):
        async def ask(prompt):
            return dict(at="A:2", expr="x*step"), None, {}

        selected = [dict(at="A:2", new="return x * step")]
        self.case["arms"]["hybrid"]["attempts"] = [
            dict(
                origin="model",
                patch="prior",
                executed=True,
                selected=selected,
                error="wrong_result",
                feedback=dict(regressed=[], repaired=[], exceptions=[], failed=[0]),
                observed=result(8),
            )
        ]
        row, p = asyncio.run(
            self.retry.recover(
                self.repo,
                self.ticket,
                self.hit,
                self.case,
                ask,
                lambda *_: self.fail("duplicate executed"),
            )
        )
        self.assertIn(row["error"], ("duplicate_ast", "duplicate_patch"))
        self.assertIsNone(p)


class NativeCompatTests(TestCase):
    def test_only_translate_the_legacy_path_interface(self):
        from scripts.aetheros_response_compat import hook

        legacy = b"def pytest_ignore_collect(path, config):\n    filename = path.basename\n    return filename.endswith('_py2.py')"
        updated = hook(legacy)
        self.assertIn(b"pytest_ignore_collect(collection_path, config)", updated)
        self.assertIn(b"filename = collection_path.name", updated)
        self.assertEqual(updated.splitlines()[-1], legacy.splitlines()[-1])
        with self.assertRaises(ValueError):
            hook(updated)

    def test_compare_original_identity(self):
        from scripts.aetheros_response_compat import verify

        data = score.read(score.EV / "compat.json")
        selector = next(iter(data["T06"]["groups"].values()))
        selector["hybrid"]["source"] = "0" * 64
        with self.assertRaises(ValueError):
            verify(data)
