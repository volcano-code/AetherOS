"""The low-cost route must reproduce the actual two controls without any generator."""

import asyncio
from contextlib import contextmanager
import json
from unittest import TestCase
from unittest.mock import patch

import test_nineteen_policy as prior
from test_21_vectors import Encoder
from aetheros.workbench import (
    auto_jobs,
    evidence_search,
    grounded_revision,
    long_agent,
    progress,
    resolution,
    rule_search,
)


class RulePolicy(TestCase):
    def setUp(self):
        self.repo = prior.fixtures.snapshot(prior.STOCK)
        self.ticket = auto_jobs.ticket("add_units", json.dumps(prior.QUANTITY))
        self.index = progress.SessionIndex(Encoder())
        self.stages = []

    @contextmanager
    def observe(self, stage):
        self.stages.append(stage)
        yield

    def generate(self, route, ticket=None):
        with (
            prior.offline([]),
            patch.object(long_agent, "transport", side_effect=AssertionError("no generator")),
        ):
            return asyncio.run(
                rule_search.generate(
                    self.repo,
                    ticket or self.ticket,
                    vectors=self.index,
                    route=route,
                    effect=self.observe,
                )
            )

    def test_comparison_matches_the_control_decisions_even_without_any_model_installed(self):
        a, b = self.generate("lexical"), self.generate("rules")
        self.assertEqual(self.stages[:3], ["probe", "read", "candidate"])
        self.assertEqual(self.stages.count("index"), 1)
        self.assertFalse(a[0]["evidence"]["misses"])
        self.assertTrue(b[0]["evidence"]["misses"])
        capture = {}

        def record(data, routes, edges, timing):
            capture.update(route=routes["lexical"], edges=edges)

        full = resolution.locate(self.repo, self.ticket, self.index, prior.trace, record=record)
        pure = evidence_search.inspect(self.repo, self.ticket, trace=prior.trace, **capture)
        for outcome, point in ((a, pure), (b, full)):
            reference = asyncio.run(
                grounded_revision.decide(
                    self.repo,
                    self.ticket,
                    None,
                    lambda *_: [],
                    prior.trace,
                    None,
                    locator=lambda *_: point,
                )
            )
            self.assertEqual(outcome[1:], reference[1:])
            self.assertEqual(outcome[1]["decision"]["origin"], "grammar")
            self.assertIn("current + extra", outcome[2]["A"])
            self.assertEqual(outcome[1]["turns"], [])
            self.assertEqual(outcome[1]["decision"]["prompts"], [])

    def test_lexical_never_touches_vectors_and_no_observed_target_cannot_be_approved(self):
        self.index = None
        self.assertIsNotNone(self.generate("lexical")[2])
        bad = auto_jobs.ticket("add_units", json.dumps([dict(prior.QUANTITY[0], actual=9)]))
        point, audit, changes = self.generate("lexical", bad)
        self.assertIsNone(changes)
        self.assertEqual(point["reason"], "not_located")
        self.assertFalse(audit["turns"])

    def test_no_effects_on_empty_incomplete_or_non_failing_examples_or_unknown_route(self):
        for rows in ([], [dict(args=[3, 2], expected=5)], [dict(prior.QUANTITY[0], actual=5)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.generate("lexical", auto_jobs.ticket("add_units", json.dumps(rows)))
        with self.assertRaises(ValueError):
            self.generate("q8")
        self.assertFalse(self.stages)
