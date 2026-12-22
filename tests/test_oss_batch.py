"""Historical repair invariants. No network, model, Git checkout or Docker required."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import pilot, pilot_batch as batch, pilot_repair, pilot_review
from aetheros.history.snapshot import digest

P0, JOBS, CLOCK = pilot.TASKS
TEXT = ("def fractional(value):\n    whole_number = int(value)\n"
        "    numerator = denominator = 1\n    return " + pilot.MIXED + "\n").encode()
CASE = replace(P0, source_sha=digest(TEXT))
INDEX = {P0.target: ["fractional", "apnumber"]}
CHOICES = '{"whole_number":"whole_number","denominator":"denominator","numerator":"abs(numerator)"}'


def turn(goal, response):
    return dict(prompt_sha256=digest(goal.encode()), response=response,
                runtime=dict(requests=1, termination_confirmed=True, cleanup_confirmed=True),
                metrics=dict(live_attempts=0, usage_source="ollama", provider_attempts=1,
                             provider_ms=1,
                             local_inference=dict(response_sha256=digest(response.encode())),
                             usage=dict(prompt_tokens=10, completion_tokens=5, total_tokens=15)))


def select(symbol):
    return turn(pilot.locate_goal(CASE, INDEX), json.dumps(dict(symbol=symbol, reason="test")))


def rejected():
    return [select("fractional"), turn(pilot.edit_goal(CASE, TEXT)[0], '{"expression":"x"}')]


class PilotBatchTests(unittest.TestCase):
    def test_source_allowlist_and_bm25_do_not_read_tests(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for path in P0.paths:
                file = root / path
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_text("def " + file.stem + '():\n    """Formatting mixed fractions."""\n')
            (root / "tests.py").write_text("def expected(): raise AssertionError")
            for mode in (False, True):
                index = pilot.index_for(P0, root, evidence=mode)
                prompt = pilot.locate_goal(P0, index)
                self.assertNotIn("expected", prompt)
                self.assertNotIn(P0.parent, prompt)
                self.assertNotIn(P0.symbol, prompt)
                self.assertEqual(len(index), 4)

    def test_stop_wrong_symbol_and_missing_evidence_never_dispatch_edit(self):
        for symbol, status in (("STOP", "stopped"), ("apnumber", "outside_edit_scope"),
                               ("other", "invalid_selection")):
            row, diff = batch.reconstruct(CASE, INDEX, TEXT, [select(symbol)])
            self.assertEqual(row["status"], status)
            self.assertIsNone(diff)
            with self.assertRaises(ValueError):
                batch.reconstruct(CASE, INDEX, TEXT, [select(symbol), select("fractional")])

    def test_invalid_edit_can_only_consume_one_new_structured_turn(self):
        turns = rejected()
        self.assertEqual(batch.reconstruct(CASE, INDEX, TEXT, turns)[0]["status"], "invalid_edit")
        turns.append(turn(pilot_repair.goal_for(CASE, TEXT), CHOICES))
        row, diff = batch.reconstruct(CASE, INDEX, TEXT, turns, recovery=True)
        self.assertEqual(row["patch_sha256"], digest(diff))
        self.assertIn(b"abs(numerator)", diff)
        with self.assertRaises(ValueError):
            batch.reconstruct(CASE, INDEX, TEXT, turns)
        with self.assertRaises(ValueError):
            batch.reconstruct(CASE, INDEX, TEXT, turns + [turns[-1]], recovery=True)

    def test_immutable_accepted_candidate_cannot_be_retried(self):
        turns = rejected()
        response = json.dumps({"expression": pilot.MIXED.replace("numerator", "abs(numerator)")})
        turns[1] = turn(pilot.edit_goal(CASE, TEXT)[0], response)
        self.assertEqual(batch.reconstruct(CASE, INDEX, TEXT, turns)[0]["status"], "proposed")
        with self.assertRaises(ValueError):
            batch.reconstruct(CASE, INDEX, TEXT, turns + [turns[-1]], recovery=True)

    def test_reject_expression_escape_and_scope_expansion(self):
        for expr in ["f'{open(1)}'", 'f"constant"', 'f"{whole_number} {str(numerator)}/{denominator}"',
                     'f"{whole_number} {numerator:{bad}}/{denominator}"']:
            with self.assertRaises(ValueError):
                pilot.render(CASE, TEXT, json.dumps(dict(expression=expr)))
        for value in [CHOICES.replace("abs(numerator)", "arbitrary()"),
                      CHOICES[:-1] + ',"file":"another.py"}', CHOICES.replace("abs(numerator)", "numerator")]:
            with self.assertRaises(ValueError):
                pilot_repair.render_fields(CASE, TEXT, value)
        with self.assertRaises(ValueError):
            pilot.render(CASE, TEXT + b"# drift", "{}")

    def test_numeric_schema_permits_abs_for_the_denominator_without_rewriting_it(self):
        choice = CHOICES.replace(':"denominator"', ':"abs(denominator)"')
        changed, diff = pilot_repair.render_fields(CASE, TEXT, choice)
        self.assertIn(b"{abs(denominator):.0f}", changed)
        self.assertIn(b"{abs(numerator):.0f}", diff)

    def test_count_order_is_a_real_change_and_cannot_add_new_statements(self):
        src = ("def example():\n    for group in groups:\n        if group:\n"
               "            for item in group:\n" + pilot.block(pilot.GUARD + "\n" + pilot.COUNT)
               + "\n").encode()
        task = replace(JOBS, source_sha=digest(src))
        after, _ = pilot_repair.render_fields(task, src, '{"first":"count","reason":"text"}')
        self.assertLess(after.index(b"count"), after.index(b"isinstance"))
        for value in ["guard", "return", "count\nprint(1)"]:
            with self.assertRaises(ValueError):
                pilot_repair.render_fields(task, src, json.dumps(dict(first=value, reason="text")))

    def test_tampered_or_nonlocal_turn_is_rejected(self):
        for mutate in [lambda v: v.update(response="modified"),
                       lambda v: v["runtime"].update(cleanup_confirmed=False),
                       lambda v: v["metrics"].update(live_attempts=1),
                       lambda v: v["metrics"]["usage"].update(total_tokens=100),
                       lambda v: v.update(prompt_sha256="0"*64)]:
            sample = select("fractional")
            mutate(sample)
            with self.assertRaises(ValueError):
                batch.reconstruct(CASE, INDEX, TEXT, [sample])

    def test_unknown_execution_stops_batch_and_preserves_start_marker(self):
        with TemporaryDirectory() as tmp, patch.object(batch, "inputs", return_value=(INDEX, TEXT)), \
                patch.object(batch.proposal, "generate", side_effect=TimeoutError) as model:
            folder = Path(tmp) / "run"
            repos = {task.repo: Path(tmp) for task in pilot.TASKS}
            with self.assertRaises(TimeoutError):
                asyncio.run(batch.generate(repos, folder, 1))
            self.assertTrue((folder / CASE.slug / "turn-1.started").is_file())
            self.assertFalse((folder / "frozen.json").exists())
            with self.assertRaises(FileExistsError):
                asyncio.run(batch.generate(repos, folder, 1))
            model.assert_awaited_once()

    def test_rejected_digest_or_policy_drift_aborts_before_checkout(self):
        frozen = dict(protocol=batch.policy(2), proposals=[])
        with patch.object(batch, "inputs") as checkout:
            with self.assertRaises(ValueError):
                batch.validate(frozen, {}, "0"*64)
            frozen["protocol"]["max_turns"] = 5
            with self.assertRaises(ValueError):
                batch.validate(frozen, {}, pilot.fingerprint(frozen))
            checkout.assert_not_called()

    def test_replay_requires_independent_runs_and_complete_denominator(self):
        row = dict(run_id=str(uuid4()), duration_ms=2)
        with self.assertRaises(ValueError):
            pilot_review.check_observations([dict(before=[row], clean=[row])])
        with self.assertRaises(ValueError):
            pilot_review.summary([], [])

    def test_a_changed_baseline_cannot_use_the_pinned_suite(self):
        for task in pilot.TASKS:
            with self.assertRaises(ValueError):
                task.assess(None, b"different", "development", True)
            with self.assertRaises(ValueError):
                task.assess(None, b"different", "invented", False)
