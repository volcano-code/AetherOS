"""Offline contrasts and model identity regression tests. No live inference."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from scripts import aetheros_contrast as agent
from scripts import aetheros_semantic_session as session
from scripts import aetheros_contrast_score as score
from scripts.aetheros_unified import Session, delivery_version, intervention_notes
from test_r56_semantic import fixture


class ContrastTests(unittest.TestCase):
    def setUp(self):
        data, self.repo = fixture()
        self.ticket = session.engine.parse(data["ticket"])
        self.hit = data["evidence"]["location"]["probes"][0]
        self.group = data["evidence"]["attempts"][0]["selected"]
        self.info = dict(samples=[], failed=[0], stable=[], diagnosis=dict(status="no_executed_if"))

    def test_coder_pin_and_name(self):
        p = agent.profile("qwen2.5-coder:14b", "b" * 64)
        self.assertEqual(p.arm, "coder")
        for bad in ("qwen3:8b", "qwen3-coder:../../other", "deepseek-r1:32b", "coder"):
            with self.assertRaises(ValueError):
                agent.profile(bad, "b" * 64)

    def test_missing_coder_never_substituted(self):
        with patch.object(agent.local_deployment, "inventory", return_value={}):
            with self.assertRaises(ValueError):
                agent.coder("/missing", "qwen3-coder:30b", "0" * 64)

    def test_check_layers_after_manifest(self):
        name = "qwen2.5-coder:14b"
        with (
            patch.object(agent.local_deployment, "inventory", return_value={name: "a" * 64}),
            patch.object(agent.models, "transport") as t,
        ):
            profile = agent.coder("/models", name, "a" * 64)
            t.return_value._mounts.assert_called_once_with(profile.arm)

    def test_baseline_pin(self):
        for p in agent.models.BASELINES:
            self.assertEqual(agent.profile(p.arm, p.pin), p)
            with self.assertRaises(ValueError):
                agent.profile(p.arm, "f" * 64)

    def test_profile_config(self):
        cfg = dict(
            contrast=True, local_model=dict(root="/unused", name="qwen3-coder:30b", pin="a" * 64)
        )
        p, _ = session.local_profile(cfg, True)
        self.assertEqual(p.arm, "coder")
        for change in [dict(rules=True), dict(contrast=False), dict(local_model={})]:
            with self.assertRaises(ValueError):
                session.local_profile(cfg | change, True)

    def test_reject_competing_modes(self):
        for flag in ("refine", "selection", "branch_diagnosis", "intervention"):
            with self.assertRaises(ValueError):
                Session.prepare(
                    SimpleNamespace(
                        cfg=dict(contrast=True, semantic=True, diagnose=True) | {flag: True}
                    )
                )

    def test_legacy_bundle_versions(self):
        flags = {}
        for n, key in enumerate(["", "diagnose", "semantic", "intervention", "contrast"], 4):
            flags[key] = True
            self.assertEqual(delivery_version(flags), f"R5-{n:02}")

    def test_prompt_uses_public_contrast(self):
        src, _, points = agent.base.analyze(self.repo, self.ticket, self.hit)
        info = dict(
            self.info,
            stable=[1],
            samples=[[["failure"]], [["normal"]]],
            diagnosis=dict(status="mixed"),
        )
        context = agent.request(self.ticket, src, points, info)["context"]
        for s in ("FAIL", "KEEP", "failure", "normal", "mixed"):
            self.assertIn(s, context)

    def test_static_rejection_never_uses_rules(self):
        part = dict(at=self.group[0]["at"], expr="undefined_identifier")

        async def ask(prompt):
            return dict(mode="single", fix=part, alternative=part, guard=part), None, {}

        with patch.object(agent.base.search.fragments, "catalog", side_effect=AssertionError):
            rows, p = asyncio.run(
                agent.decide(self.repo, self.ticket, self.hit, self.info, ask, None)
            )
        self.assertIsNone(p)
        self.assertEqual(rows[0]["error"], "static_rejection")

    def test_pair_counts_as_one_execution(self):
        async def ask(prompt):
            return (
                dict(
                    mode="pair", fix=self.group[0], alternative=self.group[1], guard=self.group[1]
                ),
                None,
                {},
            )

        calls = []

        def trace(*args):
            calls.append(args)
            return [
                dict(r, value=v) for r, v in zip(self.hit["observations"], self.ticket.expected)
            ]

        rows, p = asyncio.run(agent.decide(self.repo, self.ticket, self.hit, self.info, ask, trace))
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(p["modules"]), 2)
        self.assertIsNone(rows[0]["error"])

    def test_incomplete_execution_is_not_success(self):
        async def ask(prompt):
            return (
                dict(
                    mode="single", fix=self.group[0], alternative=self.group[1], guard=self.group[1]
                ),
                None,
                {},
            )

        rows, p = asyncio.run(
            agent.decide(self.repo, self.ticket, self.hit, self.info, ask, lambda *_: None)
        )
        self.assertIsNone(p)
        self.assertFalse(rows[0]["executed"])

    def test_contrast_display(self):
        info = dict(self.info, probes=[])
        notes = intervention_notes(dict(evidence=info, requests=1, executions=0))
        self.assertIn("no_executed_if", " ".join(notes))

    def test_workbench_keeps_weights_separate_from_repository(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        with TemporaryDirectory() as path:
            repo = Path(path) / "source"
            repo.mkdir()
            root = Path(path) / "weights"
            cfg = dict(
                source=str(repo) + "::abc",
                ticket="ticket",
                confirmed=[],
                output=str(Path(path) / "new"),
                contrast=True,
            )

            async def check_root(*args, **kwargs):
                self.assertEqual(kwargs["root"], root)
                raise RuntimeError("checked root")

            with (
                patch.object(session, "local_profile", return_value=(session.engine.MODEL, root)),
                patch.object(session.engine.Repository, "open"),
                patch.object(session.engine.delivery_bundle, "load"),
                patch.object(session.engine, "parse"),
                patch.object(session, "repair", check_root),
            ):
                with self.assertRaisesRegex(RuntimeError, "checked root"):
                    session.propose(cfg)


class BlindAuditTests(unittest.TestCase):
    def setUp(self):
        self.files = {
            name: score.read(score.EV / (name + ".json"))
            for name in ("tickets", "answers", "batch", "plan", "checks")
        }
        self.row = self.files["batch"]["cases"]["H13"]["arms"]["q8"]["rows"][0]

    def test_verify(self):
        self.assertEqual(score.recount(**self.files), score.read(score.EV / "report.json"))

    def test_bad_held_hash(self):
        self.files["answers"]["H13"]["after"].clear()
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_no_public_input_reuse(self):
        ans = self.files["answers"]["H13"]
        ans["inputs"][0] = self.files["tickets"]["H13"]["inputs"][0]
        plan = self.files["plan"]
        plan["held"] = score.fingerprint(self.files["answers"])
        self.files["batch"]["plan"] = score.fingerprint(plan)
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_wrong_model(self):
        self.row["turn"]["model"] = "f" * 64
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_excess_budget(self):
        record = self.files["batch"]["cases"]["H13"]["arms"]["q8"]
        record["rows"].append(deepcopy(self.row))
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_unconfirmed_shutdown(self):
        self.files["batch"]["sessions"]["r32"]["removed"] = False
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_missing_arm(self):
        del self.files["batch"]["cases"]["H13"]["arms"]["rules"]
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_outcome_mismatch(self):
        self.row["observed"][0]["value"] = ["value", "altered"]
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_reject_unsubmitted_grade(self):
        self.files["checks"]["H13"]["held"]["other"] = []
        with self.assertRaises(ValueError):
            score.recount(**self.files)

    def test_supplement_keeps_source_bytes(self):
        from scripts import aetheros_contrast_native as extra

        report = score.read(score.EV / "supplement.json")
        results = report["results"]
        self.assertEqual(extra.recount(self.files["checks"], results), report)
        row = next(iter(results["H12"].values()))
        row["q8"]["source"] = "0" * 64
        with self.assertRaises(ValueError):
            extra.recount(self.files["checks"], results)

    def test_exact_paired_sign(self):
        from scripts.aetheros_contrast_report import sign

        self.assertEqual(sign(0, 0), 1)
        self.assertEqual(sign(2, 1), 1)
        self.assertEqual(sign(6, 0), sign(0, 6))
        self.assertEqual(sign(6, 0), 0.03125)
