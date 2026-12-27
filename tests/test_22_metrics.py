"""Never credit a public pass, a historical miss or a rule recovery to a model."""

from unittest import TestCase
from test_22_study import example
from test_22_recovery import BAD, GOOD
import test_nineteen_policy as prior


class Metrics(TestCase):
    def test_score_counts_receipts_not_public_claims(self):
        from aetheros.history import study_score as s

        _, _, record, _, _, _ = example()
        arm = record["audit"]["arms"]["agent"]
        passed = s.item(arm, dict(status="passed", origin="model"), True)
        self.assertTrue(passed["recovered"])
        self.assertEqual(passed["model_executions"], 2)
        self.assertEqual(passed["requests"], 3)
        self.assertTrue(passed["first_failed"])
        self.assertTrue(passed["remaining"])
        failed = s.item(arm, dict(status="hidden_failed", origin="model"), True)
        self.assertFalse(failed["recovered"])
        self.assertEqual(failed["failure"], "hidden_failed")
        with self.assertRaises(ValueError):
            s.item(arm, dict(status="passed", origin="grammar"), True)

    def test_execution_rate_retains_every_refusal(self):
        from aetheros.history import study_score as s

        results = []
        for replies in (
            [prior.DIAG, GOOD],
            [prior.DIAG, BAD, None, None],
            [prior.DIAG, None, None, GOOD],
        ):
            _, _, record, _, _, _ = example(replies)
            arm = record["audit"]["arms"]["agent"]
            results.append(
                s.item(arm, dict(status="passed", origin=arm["decision"]["origin"]), True)
            )
        summary = s.totals(results)
        self.assertEqual(summary["independent"], 3)
        self.assertEqual(summary["model"], 2)
        self.assertEqual(summary["rules"], 1)
        self.assertEqual(summary["recovered"], 0)
        self.assertEqual(summary["first_failed"], 1)
        self.assertEqual(summary["rule_recovery"], 1)
        self.assertEqual(summary["edit_requests"], 7)
        self.assertEqual(summary["model_executions"], 3)
        self.assertEqual(summary["executed_tasks"], 3)
        self.assertEqual(summary["execution_rate"], round(3 / 7, 4))

    def test_pairs_and_descriptive_interval_keep_full_denominator(self):
        from aetheros.history import study_score as s

        result = s.pairs(
            {
                str(i): {
                    "arms": {
                        "agent": dict(independent=i % 2 == 0, source="model"),
                        "rules": dict(independent=i < 2),
                    }
                }
                for i in range(5)
            },
            "agent",
            "rules",
        )
        self.assertEqual(
            result,
            dict(
                both=["0"],
                neither=["3"],
                left_only=["2", "4"],
                right_only=["1"],
                net=1,
                direct_left_only=["2", "4"],
            ),
        )
        self.assertEqual(s.wilson(12, 24), [0.3143, 0.6857])
        self.assertEqual(s.wilson(0, 1)[0], 0)
        self.assertIsNone(s.wilson(0, 0))
        with self.assertRaises(ValueError):
            s.wilson(2, 1)

    def test_feedback_is_bound_to_the_actual_observations_even_without_git_or_ollama(self):
        from copy import deepcopy
        from dataclasses import replace
        from aetheros.history import study_score as s

        _, ticket, record, _, _, _ = example()
        audit = record["audit"]
        s.check_feedback(ticket, audit)
        with self.assertRaises(ValueError):
            s.check_feedback(replace(ticket, issue="a different issue"), audit)
        for field, changed in {
            "program": "0" * 64,
            "receipt": "f" * 64,
            "batch": "1" * 64,
            "regressed": [10],
            "outputs": "",
            "progress": "same_output",
            "focus": "other",
        }.items():
            other = deepcopy(audit)
            other["arms"]["agent"]["correction"]["records"][-1][field] = changed
            with self.subTest(field=field), self.assertRaises(ValueError):
                s.check_feedback(ticket, other)

    def test_do_not_drop_corrections_at_the_last_round_or_credit_earlier_static_failure(self):
        from aetheros.history import study_score as s

        for replies, expected in (
            ([prior.DIAG, None, BAD, GOOD], (True, True, True, False)),
            ([prior.DIAG, None, None, BAD], (True, False, False, False)),
            ([prior.DIAG, None, GOOD], (False, False, False, True)),
        ):
            _, _, record, _, _, _ = example(replies)
            arm = record["audit"]["arms"]["agent"]
            result = s.item(arm, dict(status="passed", origin=arm["decision"]["origin"]), True)
            self.assertEqual(
                (
                    result["first_failed"],
                    result["remaining"],
                    result["recovered"],
                    result["first_execution_won"],
                ),
                expected,
            )
            self.assertEqual(result["direct_free"] + result["constrained"], result["model"])

    def test_review_timeline_shows_decisions_without_prompts_code_or_secret_oracle_rows(self):
        from aetheros.history import study_score as s
        import json

        _, _, record, _, _, _ = example([prior.DIAG, None, BAD, GOOD])
        a = record["audit"]["arms"]["agent"]
        result = s.item(a, dict(status="passed", origin="model"), True)
        events = s.timeline(a)
        self.assertEqual([v["stage"] for v in events], ["diagnose", "edit", "correct", "correct"])
        self.assertEqual(
            [v["execution"] for v in events],
            ["diagnosis", "static_reject", "public_fail", "public_pass"],
        )
        self.assertEqual(events[3]["uses"], events[2]["feedback"])
        self.assertEqual(events[2]["failed"], len(prior.QUANTITY))
        self.assertEqual(sum(e["tokens"] for e in events), result["total_tokens"])
        self.assertEqual(sum(e["elapsed_ms"] for e in events), result["model_ms"])
        for key in (
            "prompt",
            "expected",
            "actual",
            "response",
            "code",
            "observations",
            "inputs",
            "sites",
            "hidden",
        ):
            self.assertNotIn('"' + key + '":', json.dumps(events))

    def test_rule_fallback_has_no_model_token_cost_or_invented_feedback(self):
        from aetheros.history import study_score as s

        _, _, record, _, _, _ = example([prior.DIAG, BAD, None, None])
        arm = record["audit"]["arms"]["agent"]
        events = s.timeline(arm)
        self.assertEqual(events[-1]["stage"], "rule")
        self.assertEqual(events[-1]["execution"], "public_pass")
        self.assertEqual(events[-1]["tokens"], 0)
        self.assertIsNone(events[-1]["uses"])
        self.assertIsNone(events[-1]["feedback"])

    def test_recompute_the_enriched_ticket_for_cross_file_aliases(self):
        from aetheros.history import study_score as s
        import test_sixteen as linked

        _, ticket, record, _, _, _ = example(
            [prior.DIAG, dict(expression="amount + cost(amount)", second="amount * 3")],
            files=linked.FILES,
            issue="invoice amount",
            rows=prior.INVOICE,
        )
        audit = record["audit"]
        self.assertTrue(audit["arms"]["agent"]["decision"]["alias_grounded"])
        self.assertTrue(audit["arms"]["agent"]["correction"]["records"])
        s.check_feedback(ticket, audit)
        chosen = audit["location"]["probes"][audit["location"]["choice"]]
        chosen["edge"]["name"] = "wrong_import"
        with self.assertRaises(ValueError):
            s.check_feedback(ticket, audit)
