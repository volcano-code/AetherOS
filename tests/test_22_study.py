"""The workbench and study use the same locator, budget, tools, validator and recovery policy."""

import asyncio
import json
from copy import deepcopy
from unittest import TestCase, mock
import test_nineteen_policy as prior
import test_sixteen as fixture
import test_21_vectors as vectors
from test_22_recovery import GOOD, BAD
from aetheros.workbench import auto_jobs, vector_index
from aetheros.history import eighteen


def example(
    replies=None, models=("agent",), files=prior.STOCK, issue="add_units", rows=prior.QUANTITY
):
    from aetheros.history import repair_study as study

    repo = fixture.snapshot(files)
    ticket = auto_jobs.ticket(issue, json.dumps(rows))
    requested = []
    with prior.offline(replies or [prior.DIAG, BAD, GOOD]) as prompts:
        client = study.runtime.transport(eighteen.MODEL)

        async def execute():
            async with client.session("q8") as (complete, session):
                raw = study.runtime.autopilot.requester(client, "q8", complete)

                async def ask(arm, prompt):
                    requested.append(arm)
                    return await raw(prompt)

                return await study.pair(
                    repo,
                    ticket,
                    models,
                    vector_index.VectorIndex(vectors.Encoder()),
                    prior.trace,
                    lambda *_: [],
                    ask,
                )

        record, programs = asyncio.run(execute())
    return repo, ticket, record, programs, requested, prompts


class Study(TestCase):
    def test_same_location_fair_rules_unique_probes_and_reviewable_recovery(self):
        from aetheros.history import repair_study as s

        repo, ticket, record, programs, requested, prompts = example()
        self.assertEqual(requested, ["agent"] * 3)
        self.assertIn("expected", prompts[-1]["context"])
        arms = record["audit"]["arms"]
        self.assertEqual(list(arms), ["pure", "rules", "agent"])
        self.assertEqual(
            arms["rules"]["decision"]["location_sha256"],
            arms["agent"]["decision"]["location_sha256"],
        )
        self.assertEqual(arms["agent"]["correction"]["outcome"], "corrected_public")
        keys = [e["request"] for e in record["stream"]]
        self.assertEqual(len(keys), len(set(keys)))
        with mock.patch.object(s, "verify_read", return_value=[]):
            self.assertEqual(
                programs, asyncio.run(s.replay(repo, ticket, record, ["agent"], set()))
            )
        s.validate_recovery(arms["agent"])
        for field in ("round", "uses", "request", "patch", "receipt"):
            mutated = deepcopy(arms["agent"])
            mutated["correction"]["records"][-1][field] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                s.validate_recovery(mutated)
        forged = deepcopy(arms["agent"])
        forged["correction"]["outcome"] = "first_pass"
        with self.assertRaises(ValueError):
            s.validate_recovery(forged)

    def test_tapes_are_bound_to_query_input_observations_and_policy(self):
        from aetheros.history import repair_study as s

        repo, ticket, record, _, _, _ = example(
            [prior.DIAG, GOOD, prior.DIAG, GOOD], ["guided", "agent"]
        )

        def check(doc):
            with (
                mock.patch.object(s, "verify_read", return_value=[]),
                self.assertRaises((ValueError, s.resolution.IndexUnavailable)),
            ):
                asyncio.run(s.replay(repo, ticket, doc, ["guided", "agent"], set()))

        extra = deepcopy(record)
        extra["stream"] += extra["stream"][:1]
        check(extra)
        wrong = deepcopy(record)
        wrong["index"]["query"] = "a" * 64
        check(wrong)
        stale = deepcopy(record)
        stale["audit"]["arms"]["agent"]["decision"]["policy"] = "unapproved"
        check(stale)
        missing = deepcopy(record)
        missing["audit"]["arms"]["agent"]["turns"].pop()
        check(missing)

    def test_rule_rescue_can_never_be_relabelled_as_a_model_recovery(self):
        from aetheros.history import repair_study as s

        _, _, record, _, _, _ = example([prior.DIAG, BAD, None, None])
        item = record["audit"]["arms"]["agent"]
        self.assertEqual(item["correction"]["outcome"], "rules_public")
        s.validate_recovery(item)
        item["correction"]["outcome"] = "corrected_public"
        with self.assertRaises(ValueError):
            s.validate_recovery(item)
