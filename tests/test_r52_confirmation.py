"""The second cohort cannot replace or share tasks with the primary blind study."""

import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import test_r52_replay as fixture
import json
import unittest

from aetheros.history import reliable_confirmation as trial
from aetheros.history import reliable_study as base


class Protocol(unittest.TestCase):
    def test_matching_inputs_verified_replay_scoring_and_no_second_request(self):
        data, answer = fixture.fixtures(12)
        client, sessions = fixture.transport()
        with (
            TemporaryDirectory() as tmp,
            patch.object(trial, "EV", Path(tmp)),
            patch.object(base.long_agent, "transport", return_value=client),
            patch.object(base.base.protocol, "inputs", fixture.inputs),
            patch.object(base.vector_index.VectorIndex, "score", fixture.vectors),
            patch.object(base.execution_context, "spectrum", fixture.trace),
            patch("builtins.print"),
        ):
            base.write(trial.EV / "policy.json", trial.policy())
            plan = trial.register(data)
            folder = trial.EV / "generation"
            asyncio.run(trial.generate(data, plan, {}, folder))
            batch = base.read(folder / "frozen.json")
            self.assertEqual(len(sessions), 12)
            with patch.object(
                client, "session", side_effect=AssertionError("replay started inference")
            ):
                programs = asyncio.run(trial.replay(data, plan, batch, {}, execute=True))
                self.assertEqual(programs, asyncio.run(trial.replay(data, plan, batch, {})))
                self.assertEqual(len(programs), 24)
                observations = {
                    k: {arm: v["after"][4:] for arm in trial.ARMS}
                    for k, v in answer["controls"].items()
                }
                summary = trial.summarize(data, plan, batch, answer, observations)
                self.assertEqual(summary["paired"]["both"], plan["tasks"])
                observations["F02"]["scoped"] = [["value", False]] * 5
                score = trial.summarize(data, plan, batch, answer, observations)
                self.assertEqual(score["paired"]["reliable"], ["F02"])
                for name in trial.ARMS:
                    self.assertEqual(score["totals"][name]["requests"], 12)
                alt = deepcopy(batch)
                rows = alt["records"]["F01"]["arms"]
                rows["scoped"] = deepcopy(rows["reliable"])
                alt["seal"] = base.fingerprint(alt["records"])
                with self.assertRaises(ValueError):
                    asyncio.run(trial.replay(data, plan, alt, {}))
                (trial.EV / "controls.json").write_text("{}")
                with self.assertRaisesRegex(ValueError, "already published"):
                    asyncio.run(trial.generate(data, plan, {}, trial.EV / "forbidden"))

    def test_reusing_primary_parents_or_old_registration_fails(self):
        data = base.read(base.EV / "blind/public.json")
        with self.assertRaises(ValueError):
            trial.register(data)
        sample = deepcopy(data)
        sample["tickets"] = dict(list(sample["tickets"].items())[:16])
        with self.assertRaisesRegex(ValueError, "overlap"):
            trial.register(sample)

    def test_repeated_operator_wrong_order_or_small_sample_rejected(self):
        data = base.read(base.EV / "blind/public.json")
        fresh = dict(
            data,
            tickets={
                k: dict(v, parent=f"{i:040x}", issue="different issue " + k)
                for i, (k, v) in enumerate(data["tickets"].items())
                if i < 12
            },
        )
        fresh["commitment"] = "b" * 64
        plan = trial.register(fresh)
        self.assertEqual(plan["order"]["F01"], ["reliable", "scoped"])
        self.assertEqual(plan["order"]["F02"], ["scoped", "reliable"])
        self.assertEqual(plan["primary"], base.fingerprint(data))
        short = deepcopy(fresh)
        short["tickets"].pop("F12")
        with self.assertRaises(ValueError):
            trial.register(short)
        changed = deepcopy(plan)
        changed["order"]["F02"].reverse()
        with self.assertRaises(ValueError):
            trial.validate(fresh, changed, {})

    def test_independent_claim_requires_public_pass_correct_location_and_exact_types(self):
        def arm(passed):
            return {
                "program": "digest" if passed else None,
                "attempts": [{"status": "public_pass" if passed else "failed"}],
            }

        controls = {"hidden": [4], "after": [None] * 4 + [["value", False]]}
        correct = [["value", False]]
        self.assertEqual(trial.grade_arm(arm(True), True, controls, correct), "passed")
        self.assertEqual(
            trial.grade_arm(arm(True), True, controls, [["value", 0]]), "hidden_failed"
        )
        self.assertEqual(trial.grade_arm(arm(True), False, controls, None), "wrong_location")
        self.assertEqual(trial.grade_arm(arm(False), True, controls, None), "failed")
        with self.assertRaises(ValueError):
            trial.grade_arm(arm(False), True, controls, correct)
        with self.assertRaises(ValueError):
            trial.grade_arm(arm(True), True, controls, [])

    def test_prior_controls_and_old_held_out_examples_cannot_be_accepted(self):
        old = base.read(base.EV / "blind/controls.json")
        self.assertGreaterEqual(len(old["tasks"]), 12)
        with self.assertRaisesRegex(ValueError, "overlap"):
            trial.disjoint(json.loads(json.dumps(old)))
