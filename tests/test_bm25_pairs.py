"""Public pairs regression tests. No Docker, private sets or generation required."""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from aetheros.ledger.store import SQLiteEventStore
from aetheros.pairs import generate
from aetheros.pairs.audit import validate_batch, verify_scores
from aetheros.pairs.cases import CASES, TARGET
from aetheros.pairs.grade import check_qa
from aetheros.pairs.metrics import summarize
from aetheros.pairs.protocol import (
    FOLDER, completion, context, digest, load, parse, registered, slots,
)
from scripts import aetheros_pairs as cli


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = registered()

    def test_protocol_matches_original_registration(self):
        self.assertEqual(digest(self.plan), cli.PLAN_SHA)
        self.assertEqual(len(self.plan["slots"]), 16)
        self.assertEqual(self.plan["screen"]["public_tasks_and_demos"], 13)
        self.assertFalse(self.plan["screen"]["private_content_opened"])

    def test_interleaved_by_subject_and_category(self):
        order = list(slots())
        self.assertEqual("".join(a for _, a in order), "ABBA" * 4)
        for i in range(0, 16, 2):
            self.assertIs(order[i][0], order[i+1][0])
        for category in ("priority", "time", "units", "state"):
            self.assertCountEqual([a for c, a in order[::2] if c.category == category], "AB")

    def test_only_the_citation_field_differs_even_on_wire(self):
        for case in CASES:
            a, b = [context(case, k)[0] for k in ("A", "B")]
            self.assertEqual(a["citations"], [])
            self.assertEqual(b["source"], case.task.before)
            self.assertEqual(a["target"], TARGET)
            self.assertEqual(set(a), {"target", "source", "issue", "citations"})
            self.assertTrue(b["citations"])
            for item in b["citations"]:
                self.assertNotEqual(item["path"], TARGET)
                self.assertEqual(item["text"], case.files()[item["path"]].strip())
            requests = []
            for base in (a, b):
                _, broker = completion(base)
                wire = json.loads(broker.body)
                self.assertNotIn("tools", wire)
                user = wire["messages"][-1]
                user["content"] = json.loads(user["content"])
                self.assertEqual(user["content"], dict(base, reply={"replacement": None}))
                del user["content"]["citations"]
                requests.append(wire)
            self.assertEqual(requests[0], requests[1])
        self.assertTrue(all(s["context_bytes"] <= 1200 for s in self.plan["slots"]))

    def test_reference_checks_cannot_be_swapped(self):
        rows = load(FOLDER / "qa.json")
        check_qa(rows)
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            check_qa(rows)

    def test_reject_wrong_contract_or_extra_actions(self):
        task = CASES[0].task
        for data in ({"replacement": task.reference, "path": "other.py"},
                     {"replacement": task.reference + "\nx = 0"},
                     {"replacement": "def announcer(feeds):\n    import math"},
                     {"replacement": "def announcer(other): return 1"},
                     {"replacement": None}):
            with self.assertRaises(ValueError):
                parse(task, json.dumps(data))
        self.assertEqual(parse(task, json.dumps({"replacement": task.equivalent})), task.equivalent)

    def test_lost_call_is_spent_and_reopening_cannot_reissue(self):
        with SQLiteEventStore() as store:
            with patch.object(generate, "attempt", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    generate.run(store, self.plan, cli.REGISTRATION)
            with patch.object(generate, "attempt", return_value={"status": "interrupted"}) as invoke:
                with patch("builtins.print"):
                    events = generate.run(store, self.plan, cli.REGISTRATION)
                    self.assertEqual(events, generate.run(store, self.plan, cli.REGISTRATION))
                self.assertEqual(invoke.await_count, 15)
                self.assertEqual(events[2]["payload"]["status"], "interrupted")
                with self.assertRaises(ValueError):
                    generate.run(store, self.plan, "another")


class PublishedBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.batch = cli.read_batch()
        cls.grades, cls.summary = cli.replay(cls.plan, cls.batch)

    def test_fixed_denominators_and_accounting(self):
        s = self.summary
        self.assertEqual(sum(s["fixed_grid"].values()), 8)
        self.assertEqual(sum(s["valid_grid"].values()), s["valid_pairs"])
        self.assertEqual(s["gain"], s["fixed_grid"]["only_B"] - s["fixed_grid"]["only_A"])
        for arm, metrics in s["arms"].items():
            self.assertEqual(metrics["denominator"], 8)
            self.assertEqual(metrics["passed"], s["fixed_grid"]["both"] + s["fixed_grid"]["only_" + arm])
            usage = metrics["usage"]["total_tokens"]
            if usage and metrics["passed"]:
                self.assertEqual(metrics["tokens_per_success"], usage / metrics["passed"])

    def test_incomplete_reordered_or_edited_attempts_rejected(self):
        events = load(cli.EVIDENCE / "frozen.json")
        for altered in (events[:-1], events[:1] + list(reversed(events[1:]))):
            with self.assertRaises(ValueError):
                validate_batch(self.plan, altered, cli.REGISTRATION)
        events[2]["payload"]["response"] = "{}"
        with self.assertRaises(ValueError):
            validate_batch(self.plan, events, cli.REGISTRATION)

    def test_grades_must_match_exact_candidate_and_containers(self):
        data = deepcopy(self.grades)
        data[0], data[1] = data[1], data[0]
        with self.assertRaises(ValueError):
            verify_scores(self.batch, data)
        data = deepcopy(self.grades)
        row = next(item for item in data if item["grades"])
        row["grades"]["independent"]["run_id"] = row["grades"]["development"]["run_id"]
        with self.assertRaises(ValueError):
            verify_scores(self.batch, data)

    def test_missing_slot_prevents_recommendation_and_cost_imputation(self):
        batch, grades = list(self.batch), deepcopy(self.grades)
        task, arm, _, _ = batch[0]
        batch[0] = (task, arm, {"slot": 1, "status": "interrupted"}, None)
        grades[0] = {"slot": 1, "grades": {}}
        verify_scores(batch, grades)
        s = summarize(self.plan, batch, grades)
        self.assertLess(s["valid_pairs"], 8)
        self.assertEqual(sum(s["fixed_grid"].values()), 8)
        self.assertEqual(s["decision"], "investigate")
        for value in ("calls", "tokens_per_success"):
            self.assertIsNone(s["arms"]["A"][value])

    def test_raw_values_must_reproduce_typed_scores(self):
        from aetheros.pairs.observations import verify_observations
        records = load(cli.EVIDENCE / "observations.json")
        row = next(r for r in records if r["grades"].get("independent", {}).get("status") == "passed")
        row["values"]["independent"][0] = {"unexpected": True}
        with self.assertRaises(ValueError):
            verify_observations(self.batch, self.grades, records)
