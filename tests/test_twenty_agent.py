"""Model edits use bound expression sites. Only reviewed examples reach the model."""

import asyncio
import json
from unittest import TestCase, mock

import test_nineteen_policy as prior
import test_sixteen as fixtures
from test_twenty_edit import fixture, FORWARD, select

from aetheros.history import eighteen, nineteen, ten_model
from aetheros.ledger import canonical_json
from aetheros.workbench import auto_jobs, expression_agent as agent, expression_edit as edit
from aetheros.workbench import expression_prompt as drafting, grounded_revision, long_agent
from aetheros.workbench.autopilot import Ticket


def proposal(*pairs):
    return dict(edits=[dict(at=k, new=v) for k, v in pairs])


FIX = proposal(("A1", "current + extra"))
BOTH = proposal(("A1", "amount + cost(amount)"), ("B1", "amount * 3"))


def run(replies, files=prior.STOCK, issue="add_units", examples=prior.QUANTITY):
    repo = fixtures.snapshot(files)
    ticket = auto_jobs.ticket(issue, json.dumps(examples))
    with prior.offline(replies) as prompts:
        location, audit, changes = asyncio.run(agent.generate(repo, ticket, eighteen.MODEL))
    return location, audit, changes, prompts


class Feedback(TestCase):
    def test_validator_specific_second_prompt_preserves_original(self):
        for text, why, helpful in [
            ("value + extra", "unknown_name", "current"),
            ("return current + extra", "compile_error", "expression"),
            ("(current - extra)", "unchanged", "same"),
            ("open(current)", "protected_effect", "effect"),
            ("balance(current)", "new_call", "call"),
            ("current.__class__", "protected_effect", "effect"),
        ]:
            with self.subTest(why=why):
                _, audit, changes, prompts = run([prior.DIAG, proposal(("A1", text)), FIX])
                self.assertEqual(audit["decision"]["policy"], "R4-20")
                self.assertEqual(audit["decision"]["errors"], [why])
                self.assertEqual(audit["decision"]["counts"]["model_executions"], 1)
                self.assertEqual(audit["attempts"][0]["edits"][0]["proof"]["role"], "return")
                self.assertIn("current + extra", changes["A"])
                self.assertEqual([p["stage"] for p in prompts[1:]], ["edit", "correct"])
                self.assertIn(why, prompts[2]["context"])
                self.assertIn(helpful, prompts[2]["context"].lower())
                self.assertIn("current - extra", prompts[2]["context"])

    def test_unbound_feedback_says_what_is_already_available(self):
        code = "def repair(n):\n    out = n - 1\n    return out\n"
        repo, sites = fixture(code)
        table = edit.catalog(repo, sites)
        failure = drafting.hint(table, [dict(at="A1", new="out + 1")], "unbound_local")
        self.assertIn("n", failure["available"])
        self.assertNotIn("out", failure["available"])
        self.assertIn("before", failure["hint"])

    def test_signature_is_in_correction_not_inferred_from_expected_rows(self):
        repo, sites = fixture(FORWARD)
        table = edit.catalog(repo, sites)
        at = select(table, "keywords", "invoke(value)")
        hint = drafting.hint(table, [dict(at=at, new="bogus=upper")], "signature_mismatch")
        self.assertIn("low", hint["signature"])
        self.assertIn("upper", hint["available"])
        self.assertNotIn("bogus", hint["signature"])
        self.assertIn("keyword", hint["hint"])

    def test_duplicate_ast_is_not_executed_twice_and_regression_is_observable(self):
        one = proposal(("A1", "amount + cost(amount)"))
        again = proposal(("A1", "(amount + cost(amount))"))
        _, audit, changes, prompts = run(
            [prior.DIAG, one, again, BOTH], fixtures.FILES, "invoice amount", prior.INVOICE
        )
        self.assertEqual(audit["status"], "public_pass")
        self.assertEqual(audit["runs"], 2)
        self.assertEqual([e["error"] for e in audit["rejected"]], ["wrong_result", "duplicate_ast"])
        self.assertTrue(audit["rejected"][1]["repeated"])
        self.assertIn("6", prompts[2]["context"])
        self.assertIn("duplicate_ast", prompts[3]["context"])
        self.assertEqual(set(changes), {"A", "B"})

    def test_real_public_result_anchors_next_try_and_shares_rule_budget(self):
        _, audit, changes, prompts = run([prior.DIAG, proposal(("A1", "extra - current")), FIX])
        self.assertEqual(audit["runs"], 2)
        self.assertIn("wrong_result", prompts[2]["context"])
        self.assertEqual(audit["rejected"][0]["actual"], ["value", 1])
        self.assertEqual(audit["rejected"][0]["expected"], ["value", 5])
        self.assertEqual(audit["selected"], 1)
        self.assertTrue(changes)
        _, fallback, _, prompts = run([prior.DIAG, None, None, None])
        self.assertEqual(fallback["decision"]["origin"], "grammar")
        self.assertEqual(fallback["decision"]["counts"]["edits"], 3)
        self.assertEqual(fallback["decision"]["counts"]["model_executions"], 0)
        self.assertLessEqual(fallback["runs"], 6)
        self.assertIn("output_truncated", prompts[3]["context"])

    def test_no_location_and_unverified_are_not_success(self):
        _, audit, changes, prompts = run([], issue="xyzabc")
        self.assertIsNone(changes)
        self.assertFalse(prompts)
        self.assertEqual(audit["status"], "not_located")
        _, audit, _, _ = run([prior.DIAG, FIX], examples=[])
        self.assertEqual(audit["status"], "unverified")
        self.assertEqual(audit["runs"], 0)
        self.assertEqual(audit["decision"]["counts"]["model_executions"], 0)

    def test_prompt_hides_driver_and_limits_transport_payload(self):
        repo, sites = fixture(FORWARD)
        ticket = Ticket("bound issue " + "很长" * 4096, [], [], [], "DO_NOT_COPY_ADAPTER")
        table = edit.catalog(repo, sites)
        spec = drafting.prompt(
            ticket, dict(sites=sites), {"A": FORWARD}, table, [], "inspect_branch", [], []
        )
        self.assertNotIn(ticket.adapter, canonical_json(spec))
        self.assertIn("A1", spec["context"])
        self.assertLessEqual(
            len(
                canonical_json(
                    [
                        dict(role="system", content=spec["system"]),
                        dict(role="user", content=spec["context"]),
                    ]
                ).encode()
            ),
            7500,
        )
        with self.assertRaisesRegex(ValueError, "invalid_choice"):
            ten_model.validate(spec["schema"], proposal(("A500", "stamp()")))

    def test_empty_partial_unknown_and_truncated_do_not_bypass_binding(self):
        for response in [proposal(), proposal(("Z90", "current + extra")), None]:
            with self.subTest(response=response):
                _, audit, _, _ = run([prior.DIAG, response, FIX])
                self.assertEqual(len(audit["rejected"]), 1)
                self.assertEqual(audit["runs"], 1)

    def test_budget_guard_counts_incomplete_execution(self):
        def trace(text, driver, rows):
            return None if "current * extra" in text else prior.trace(text, driver, rows)

        repo = fixtures.snapshot(prior.STOCK)
        t = auto_jobs.ticket("add_units", json.dumps(prior.QUANTITY))
        with (
            prior.offline([prior.DIAG, proposal(("A1", "current * extra")), FIX]),
            mock.patch.object(long_agent.ctx, "spectrum", trace),
        ):
            _, audit, _ = asyncio.run(agent.generate(repo, t, eighteen.MODEL))
        self.assertEqual(audit["decision"]["counts"]["model_executions"], 2)
        self.assertEqual(audit["events"][1]["error"], "incomplete_execution")

    def test_prospective_pair_keeps_old_controls_and_identical_diagnostic(self):
        repo = fixtures.snapshot(prior.STOCK)
        ticket = auto_jobs.ticket("add_units", json.dumps(prior.QUANTITY))
        with prior.offline([prior.DIAG, prior.FIX]) as old:
            base, _ = asyncio.run(nineteen.evaluate(repo, ticket, eighteen.MODEL))
        with prior.offline([prior.DIAG, FIX]) as new:
            batch, changes = asyncio.run(
                nineteen.evaluate(repo, ticket, eighteen.MODEL, solver=agent)
            )
        self.assertEqual(old[0], new[0])
        for arm in ("pure", "rules"):
            self.assertEqual(base["arms"][arm], batch["arms"][arm])
        self.assertEqual(base["location"], batch["location"])
        self.assertEqual(agent.descriptor(), {**grounded_revision.descriptor(), "version": "R4-20"})
        _, a, c, _ = run([prior.DIAG, FIX])
        self.assertEqual(changes["agent"], c)
        self.assertEqual(batch["arms"]["agent"]["decision"], a["decision"])


class Priorities(TestCase):
    def ranked(self, source, issue, old, new):
        repo, sites = fixture(source)
        table = edit.catalog(repo, sites)
        ticket = Ticket(issue, [[]], [["value", new]], [["value", old]])
        hit = dict(sites=sites, observations=[dict(value=ticket.actual[0], events=[])])
        order = drafting.order(ticket, hit, table, [], [])
        return table[order[0]]

    def test_changed_default_outranks_similar_preserved_settings(self):
        source = 'def repair(params):\n    return (params.get("mode", "raw"), int(params.get("keep_max_size", 3)))\n'
        best = self.ranked(
            source, "Default the mode to text. Preserve the keep max size.", ["raw", 3], ["text", 3]
        )
        self.assertEqual(best.raw, '"raw"')

    def test_overly_narrow_version_branch_precedes_unrelated_producer(self):
        src = "def repair():\n    server_version = server_version_code()\n    if 5 <= server_version < 7:\n        return True\n    return False\n"
        slot = self.ranked(src, "Enable for server version 5 and above.", None, True)
        self.assertEqual(slot.role, "condition")

    def test_conditional_assignment_prefers_the_guard_to_unreachable_value(self):
        src = "def repair(color, stored_color):\n    if color is None:\n        color = stored_color\n    return color\n"
        slot = self.ranked(src, "Prefer stored_color when set, else keep color.", "red", "blue")
        self.assertEqual(slot.role, "condition")
