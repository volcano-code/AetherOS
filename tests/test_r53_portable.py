"""Recalculate the intervention comparison without importing the evaluation implementation."""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase
import test_r53_experiment as experiment
import test_r53_search_study as search

ROOT = Path(__file__).resolve().parents[1]
spec = spec_from_file_location("retry_recount", ROOT / "docs/evidence/r5-03/retry/recount_retry.py")
audit = module_from_spec(spec)
spec.loader.exec_module(audit)


class Counts(TestCase):
    def setUp(self):
        self.stub = experiment.Paired()
        self.stub.setUp()
        self.row = self.stub.run_trial()
        self.policy = audit.read(audit.ROOT / "policy.json")

    def analyze(self, row):
        return audit.inspect(row, self.stub.data["tickets"]["one"], self.policy)

    def test_shared_draft_once_real_corrections_and_attribution(self):
        groups, physical = self.analyze(self.row)
        self.assertEqual(physical["tokens"], 38)
        self.assertEqual(physical["reused"], 1)
        self.assertEqual(groups["rules"]["requests"], 0)
        self.assertEqual(groups["ordered"]["rule"], 1)
        self.assertEqual(groups["guided"]["written"], 1)
        self.assertEqual(groups["guided"]["selected"], 1)
        self.assertEqual(groups["guided"]["matched"], 1)
        self.assertEqual(groups["guided"]["corrected_public"], 1)
        self.assertEqual(groups["guided"]["requests"], 2)
        self.assertEqual(groups["guided"]["executions"], 2)

    def test_check_ledger_feedback_prediction_and_typed_public_outcomes(self):
        for mutate in [
            lambda r: r["ledger"].pop(),
            lambda r: r["ledger"][1].update(reused=False),
            lambda r: r["arms"]["guided"]["attempts"][1].update(origin="rule"),
            lambda r: r["arms"]["guided"]["attempts"][1]["route"].update(outcome="partial"),
            lambda r: r["arms"]["guided"]["attempts"][1]["route"].update(pick="M9"),
            lambda r: r["arms"]["guided"]["attempts"][1]["route"]["turn"]["usage"].update(
                prompt_tokens=40
            ),
            lambda r: r["calls"][-1]["observed"][0].update(value=["value", True]),
            lambda r: r["calls"].append(r["calls"][-1]),
        ]:
            row = deepcopy(self.row)
            mutate(row)
            with self.assertRaises(ValueError):
                self.analyze(row)

    def test_live_probe_needs_matching_query_position_and_observation(self):
        policy = audit.read(audit.ROOT.parent / "holdout" / "policy.json")
        t = dict(issue="limit", actual=[["value", 1]])
        site = dict(path="iter.py", start=5)
        match = dict(sites={"A": site}, matched=True, observations=[dict(value=["value", 1])])
        item = dict(
            location=dict(
                probes=[match],
                choice=0,
                matches=[0],
                ambiguous=False,
                reason="observed",
                unseen_peers=0,
            ),
            editable=True,
            search_calls=[{}],
            encoder=dict(profile=policy["encoder"], query=audit.sha256(b"limit").hexdigest()),
        )
        report = dict(probes=1, reproduced=True, editable=True)
        self.assertEqual(audit._position(item, t, report, policy), (site, match))
        for mutate in (
            lambda r: r["location"].update(choice=-1),
            lambda r: r["location"].update(choice=False),
            lambda r: r["location"]["probes"][0].update(matched=False),
            lambda r: r["location"]["probes"][0]["observations"][0].update(value=["value", True]),
            lambda r: r["encoder"].update(profile="other"),
            lambda r: r["encoder"].update(query="other"),
            lambda r: r.update(search_calls=[{}] * 9),
            lambda r: r.update(editable=1),
        ):
            row = deepcopy(item)
            mutate(row)
            with self.assertRaises(ValueError):
                audit._position(row, t, report, policy)
        self.assertEqual(
            audit._position(dict(item, editable=False), t, dict(report, editable=False), policy),
            (site, None),
        )
        report["reproduced"] = False
        item["location"]["choice"] = None
        with self.assertRaises(ValueError):
            audit._position(dict(item, editable=False), t, dict(report, editable=False), policy)
        item["location"].update(ambiguous=True, reason="ambiguous", unseen_peers=3)
        with self.assertRaises(ValueError):
            audit._position(item, t, report, policy)
        self.assertEqual(
            audit._position(dict(item, editable=False), t, dict(report, editable=False), policy),
            (None, None),
        )

    def test_separate_payloads_and_rotation_do_not_imply_a_shared_first_draft(self):
        fixture = search.Blind()
        fixture.setUp()
        item = fixture.entry()
        ticket = fixture.st.data["tickets"]["one"]
        metrics, actual = audit.inspect(item, ticket, self.policy, audit.SEARCH)
        self.assertEqual((actual["requests"], actual["reused"], actual["tokens"]), (2, 0, 40))
        self.assertEqual(metrics["adaptive"]["written"], 1)
        self.assertEqual(metrics["adaptive"]["rule"], 1)
        self.assertEqual(metrics["adaptive"]["corrected_public"], 1)
        self.assertEqual(metrics["rules"]["requests"], 0)
        for mutate in (
            lambda a: a["ledger"][0].update(reused=True),
            lambda a: a["arms"]["adaptive"]["attempts"][0].update(continued="sha"),
            lambda a: a["arms"]["adaptive"]["attempts"][0].update(origin="rule"),
            lambda a: a["arms"]["adaptive"]["attempts"][1].update(
                movement={"source": "A:2", "to": "A:3", "cases": [1]}
            ),
        ):
            bad = deepcopy(item)
            mutate(bad)
            with self.assertRaises(ValueError):
                audit.inspect(bad, ticket, self.policy, audit.SEARCH)

    def test_no_location_requires_no_model_or_execution(self):
        row = self.stub.run_trial(False)
        groups, physical = self.analyze(row)
        self.assertFalse(physical["requests"])
        self.assertEqual([m["tasks"] for m in groups.values()], [1, 1, 1])
        row["calls"] = self.row["calls"]
        with self.assertRaises(ValueError):
            self.analyze(row)
