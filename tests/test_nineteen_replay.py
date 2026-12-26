"""Compare the prospective policy with recorded public evidence. No holdout input in prompts."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from test_nineteen_policy import (
    BOTH,
    DIAG,
    FIX,
    INVOICE,
    QUANTITY,
    STOCK,
    exercise,
    fixtures,
    offline,
    trace,
)

from aetheros.history import eighteen, nineteen
from aetheros.history.admit_runner import fingerprint
from aetheros.workbench import auto_jobs, long_agent
from scripts import aetheros_nineteen as cli


class ReplayTests(TestCase):
    def test_replay_uses_only_exact_receipts_and_needs_each_proof_trace_and_turn(self):
        snapshot = fixtures.snapshot(STOCK)
        ticket = auto_jobs.ticket("add_units", json.dumps(QUANTITY))
        stream = {}

        def observe(text, driver, rows):
            slot = fingerprint([text, driver, rows])
            stream[slot] = dict(request=slot, result=trace(text, driver, rows))
            return stream[slot]["result"]

        with offline([DIAG, FIX]), mock.patch.object(long_agent.ctx, "spectrum", observe):
            audit, _ = asyncio.run(nineteen.evaluate(snapshot, ticket, eighteen.MODEL))
        expected = audit["arms"]["agent"]["decision"]
        for arm in audit["arms"].values():
            for key in ("alias_grounded", "decision", "events"):
                arm.pop(key)
        record = dict(audit=audit, stream=list(stream.values()))

        def replay(entry):
            with mock.patch.object(nineteen, "verify_read", return_value=[]):
                return asyncio.run(nineteen.replay_case(snapshot, ticket, entry, "1.2.3", set()))

        self.assertEqual(replay(record), expected)
        for problem in ("extra", "changed", "turn", "dupe", "missing", "patch"):
            bad = deepcopy(record)
            agent = bad["audit"]["arms"]["agent"]
            if problem == "extra":
                bad["stream"].append(dict(request="unused", result=None))
            elif problem == "dupe":
                bad["stream"].append(bad["stream"][0])
            elif problem == "changed":
                bad["stream"][0]["result"][0]["value"][1] = 7
            elif problem == "turn":
                agent["turns"].reverse()
            elif problem == "missing":
                del agent["proofs"]["A"]
            else:
                agent["attempts"][0]["patch"] = "changed"
            with self.subTest(problem=problem), self.assertRaises(ValueError):
                replay(bad)

    def test_explicit_prospective_evaluation_consumes_only_ui_fields_and_writes_new_path(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            fixture = folder / "ticket.json"
            receipt = folder / "result.json"
            snapshot = fixtures.snapshot(fixtures.FILES)
            public = dict(issue="invoice amount", examples=INVOICE)
            for extra in (dict(hidden=[]), dict(adapter="return ENTRY(*x)"), dict(path="fees.py")):
                fixture.write_text(json.dumps(dict(public, **extra)))
                with self.assertRaises(ValueError):
                    cli.evaluate(snapshot, fixture, receipt)
                self.assertFalse(receipt.exists())
            fixture.write_text(json.dumps(public))
            with offline([dict(tool="inspect_callee"), BOTH]):
                cli.evaluate(snapshot, fixture, receipt)
            report = json.loads(receipt.read_bytes())
            _, job, _, _, _, _ = exercise("alias")
            self.assertEqual(report["arms"]["agent"], job["attempts"][0]["summary"]["decision"])
            self.assertEqual(report["scope"], "public_only")
            self.assertEqual(len(report["events"]["agent"]), 2)
            self.assertEqual(report["events"]["agent"][0]["usage"]["total_tokens"], 47)
            self.assertEqual(
                report["events"]["agent"][1]["patch"], report["arms"]["agent"]["patch"]
            )
            self.assertFalse(any(e["origin"] == "model" for e in report["events"]["rules"]))
            self.assertNotIn("response", str(report))
            self.assertNotIn("tests", report)
            self.assertNotIn("independent", report)
            with self.assertRaises(ValueError):
                cli.evaluate(snapshot, fixture, receipt)

    def test_paired_smoke_requires_matching_snapshot_decision_and_public_scope(self):
        smoke = cli.load(cli.EV / "workbench.json")
        d = smoke["attempts"][0]["summary"]["decision"]
        result = cli.load(cli.EV / "evaluation.json")
        cli.compare_smoke(smoke, result)
        for bad in [
            dict(result, revision="changed"),
            dict(result, scope="blind"),
            dict(result, model="other"),
            dict(result, arms=dict(agent=dict(d, patch="changed"))),
            dict(result, events=dict(result["events"], agent=result["events"]["agent"][:1])),
            dict(result, events=dict(result["events"], rules=result["events"]["agent"])),
        ]:
            with self.assertRaises(ValueError):
                cli.compare_smoke(smoke, bad)

    def test_public_command_uses_same_ticket_rules_no_hidden_or_oversized_issues(self):
        with TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "ticket.json"
            receipt = Path(tmp) / "result.json"
            with mock.patch.object(nineteen, "evaluate", side_effect=AssertionError("no model")):
                for issue in (" ", "new\x01line", "a" * 1201, "q\tz"):
                    fixture.write_text(json.dumps(dict(issue=issue, examples=[])))
                    with self.subTest(issue=issue[:12]), self.assertRaises(ValueError):
                        cli.evaluate(fixtures.snapshot(STOCK), fixture, receipt)
                for text in (
                    '{"issue":"a","issue":"b","examples":[]}',
                    '{"issue":"a","examples":[NaN]}',
                ):
                    fixture.write_text(text)
                    with self.assertRaises(ValueError):
                        cli.evaluate(fixtures.snapshot(STOCK), fixture, receipt)

    def test_public_review_cannot_be_relabelled_as_verified(self):
        from aetheros.history import nineteen_audit as ledger

        smoke = cli.load(cli.EV / "workbench.json")
        ledger.check_smoke(smoke)
        for mutation in ("diff", "source", "status", "suite", "run", "skipped", "policy", "count"):
            bad = deepcopy(smoke)
            attempt = bad["attempts"][-1]
            before, after = attempt["before"], attempt["after"]
            if mutation == "diff":
                attempt["diff"] += "\n"
            if mutation == "source":
                attempt["summary"]["decision"]["origin"] = "grammar"
            if mutation == "status":
                bad["status"] = "review"
            if mutation == "suite":
                after["suite"] = "changed"
            if mutation == "run":
                after["run"] = before["run"]
            if mutation == "skipped":
                after["skipped"] = 1
            if mutation == "policy":
                bad["policy"] = "changed"
            if mutation == "count":
                attempt["summary"]["decision"]["counts"]["edits"] = 0
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                ledger.check_smoke(bad)

    def test_resources_track_pinned_local_models_images_and_no_paid_activity(self):
        d = cli.load(cli.EV / "resources.json")
        self.assertEqual(d["paid_calls"], 0)
        self.assertEqual(d["downloads"], 0)
        self.assertTrue(d["q8"]["verified"])
        self.assertEqual(d["q8"]["manifest"], eighteen.MODEL.pin)
        self.assertEqual(d["coder"]["status"], "not_run")
        self.assertEqual(d["encoder"]["model"], "bge-m3:latest")
        self.assertTrue(d["encoder"]["verified"])
        self.assertEqual(d["missing_images"], [])
        self.assertEqual(d["policy"]["version"], "R4-19")

    def test_policy_parity_uses_each_public_fixture_and_excludes_hidden_scores(self):
        data = cli.load(cli.EV / "parity.json")
        from test_nineteen_policy import SCENARIOS

        self.assertEqual(list(data), list(SCENARIOS))
        for key in data:
            _, job, audit, _, _, _ = exercise(key)
            self.assertEqual(data[key]["workbench"], job["attempts"][0]["summary"]["decision"])
            self.assertEqual(data[key]["evaluation"], audit["arms"]["agent"]["decision"])
            self.assertEqual(data[key]["evaluation"], data[key]["workbench"])
            self.assertNotIn("independent", data[key]["evaluation"])

    def test_cli_rejects_unknown_source_and_no_private_data_in_checkout(self):
        from aetheros.history import nineteen_pool as pool

        with self.assertRaises(ValueError):
            pool.external(cli.EV / "local")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text('{"other/missing":"."}')
            with self.assertRaises(ValueError):
                cli.sources(path)

    def test_offline_check_recomputes_all_denominators_without_git_roots_or_models(self):
        with mock.patch.object(long_agent, "transport", side_effect=AssertionError("no model")):
            summary = cli.check()
        self.assertEqual(summary["metrics"]["model_executions"], 5)
        self.assertEqual(summary["breakdown"]["paired"]["agent_only"], ["E11"])
        self.assertEqual(summary["breakdown"]["controlled_drivers"], 12)
        self.assertEqual(summary["fixed_reply_checks"], 7)
        self.assertEqual(summary["development_cases"], 12)
        self.assertEqual(summary["reserve"]["eligible_for_blind_test"], 0)

    def test_check_fails_closed_on_changed_local_report_before_export(self):
        from shutil import copytree

        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "evidence"
            copytree(cli.EV, archive)
            with mock.patch.object(cli, "EV", archive):
                for name in (
                    "recount",
                    "development",
                    "workbench",
                    "evaluation",
                    "pool",
                    "parity",
                    "replay",
                    "resources",
                ):
                    path = archive / (name + ".json")
                    raw = path.read_bytes()
                    path.write_bytes(raw + b" ")
                    with self.subTest(name=name), self.assertRaises(ValueError):
                        cli.check()
                    path.write_bytes(raw)
