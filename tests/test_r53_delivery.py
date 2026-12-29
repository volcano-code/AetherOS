"""Public projection and approval ordering for the known repository exercises."""

from copy import deepcopy
from unittest import TestCase

from scripts import aetheros_causal_delivery as delivery
from aetheros.workbench import causal_jobs


class Receipts(TestCase):
    def setUp(self):
        self.job = dict(
            status="verified",
            binding="abc",
            checks=dict(public=dict(verdict="passed"), independent=dict(verdict="verified")),
        )
        self.walk = dict(
            job=self.job,
            errors=0,
            actions=[
                dict(action=act, status=status, binding="abc", seconds=1)
                for act, status in zip(
                    ("causal_context", "test", "accept"),
                    ("review", "passed", "verified"),
                    strict=True,
                )
            ],
            posted=[[act, 200] for act in ("causal_context", "test", "accept", "bundle")],
            digest="a" * 64,
        )

    def test_require_distinct_test_and_acceptance_before_export(self):
        delivery.actions(self.walk)
        for tamper in [
            lambda w: w["actions"].pop(1),
            lambda w: w["posted"].reverse(),
            lambda w: w["posted"].append(["revise", 200]),
            lambda w: w.update(digest=None),
            lambda w: w["actions"][-1].update(binding="other"),
            lambda w: w["job"].update(status="independent_failed"),
        ]:
            changed = deepcopy(self.walk)
            tamper(changed)
            with self.assertRaises(ValueError):
                delivery.actions(changed)

    def test_no_proposal_no_approval_or_export(self):
        walk = dict(
            self.walk,
            actions=[dict(action="causal_context", status="invalid", binding="abc", seconds=5)],
            job=dict(status="invalid", binding="abc"),
            posted=[["causal_context", 200]],
            digest=None,
        )
        delivery.actions(walk)
        with self.assertRaises(ValueError):
            delivery.actions(dict(walk, posted=walk["posted"] + [["test", 200]]))

    def test_validate_every_registered_source_and_keep_known_cases_separate(self):
        plan = delivery.registration()
        self.assertEqual(list(plan["tasks"]), ["N03", "N04"])
        self.assertEqual(plan["policy"], causal_jobs.context_descriptor())
        self.assertEqual([len(v["examples"]) for v in plan["tasks"].values()], [4, 4])

    def test_require_three_stages_to_agree_on_usage_and_credit(self):
        record = dict(
            steps=[
                dict(stage="edit", tokens=30, elapsed_ms=120, executed=False),
                dict(
                    stage="correct",
                    tokens=22,
                    elapsed_ms=110,
                    format="option",
                    executed=True,
                    witnesses=["fixed", "fixed", "stable", "stable"],
                    route=dict(choice="M1"),
                ),
            ],
            turns=2,
            decision=dict(
                method="selected",
                origin="grammar",
                policy="R5-03.3",
                counts=dict(
                    edits=2, written=1, diagnostics=1, model_executions=0, rule_executions=1
                ),
            ),
        )
        profile = delivery.registration()["model"]
        calls = [
            dict(
                stage=s,
                model=profile["pin"],
                request_sha256="a" * 64,
                elapsed_ms=t,
                usage=dict(total_tokens=q, prompt_tokens=q - 10, completion_tokens=10),
            )
            for s, q, t in [("edit", 30, 120), ("reconsider", 22, 110)]
        ]
        obj = dict(tokens=52, elapsed_ms=230, events=calls, summary=record)
        delivery.usage(obj, profile)
        for change in [
            lambda a: a["summary"]["decision"].update(method="written", origin="model"),
            lambda a: a["summary"]["steps"][0].update(tokens=1),
            lambda a: a["summary"]["steps"][1].update(witnesses=["fixed"] * 4),
            lambda a: a["events"][1].update(stage="edit"),
            lambda a: a["events"][0]["usage"].update(total_tokens=20),
        ]:
            bad = deepcopy(obj)
            change(bad)
            with self.assertRaises(ValueError):
                delivery.usage(bad, profile)
