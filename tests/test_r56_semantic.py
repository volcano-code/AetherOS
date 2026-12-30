"""Replay an actual two-file Qwen repair without inference, Docker or upstream history."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import aetheros_semantic as agent, aetheros_semantic_session as session
from scripts import aetheros_unified as ui
from aetheros.workbench.local_repository import Repository, functions
from aetheros.workbench.edit_policy import EditError

EV = Path(__file__).resolve().parents[1] / "docs/evidence/r5-06"


def fixture():
    data = json.loads((EV / "cross.json").read_bytes())
    files = {
        "pkg/service.py": b"from .arithmetic import adjust as change\n\ndef update(value, step):\n    return change(value,step,2) - 1\n",
        "pkg/arithmetic.py": b"def adjust(a,b,scale):\n    return a-b*scale\n",
        "pkg/__init__.py": b"",
    }
    rev = data["summary"]["revision"]
    index = [item for p in sorted(files) for item in functions(p, files[p], rev)]
    repo = Repository("fixture56", rev, files, index, [])
    return data, repo


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.data, self.repo = fixture()
        self.record = self.data["evidence"]
        self.hit = self.record["location"]["probes"][0]
        self.ticket = session.engine.parse(self.data["ticket"])
        self.sources, self.profile, self.points = agent.analyze(self.repo, self.ticket, self.hit)
        self.group = self.record["attempts"][0]["selected"]

    def replay(self):
        return asyncio.run(
            session.repair(
                self.repo, self.ticket, self.data["summary"]["diagnosis"]["confirmed"], self.record
            )
        )

    def compile(self, group):
        return agent.compile_group(self.repo, self.hit, self.sources, self.profile, group)

    def test_actual_pair(self):
        evidence, diff = self.replay()
        self.assertEqual(diff, self.data["patch"])
        self.assertEqual(evidence["origin"], "written")
        self.assertEqual(self.data["summary"]["requests"], 1)
        self.assertEqual(self.data["summary"]["rule_attempts"], 0)
        self.assertEqual(
            sorted(self.compile(self.group)["modules"]), ["pkg/arithmetic.py", "pkg/service.py"]
        )

    def test_reject_mixed_receipts(self):
        self.record["attempts"][0]["turn"]["response"] = "{}"
        with self.assertRaises(ValueError):
            self.replay()

    def test_reject_changed_trace(self):
        self.record["calls"][-1]["request"] = "0" * 64
        with self.assertRaises(ValueError):
            self.replay()

    def test_dead_anchor(self):
        with self.assertRaises(EditError):
            self.compile([dict(at="A:100", expr="0")])

    def test_atomic_failure(self):
        original = deepcopy(self.repo.files)
        for expr in ["bad(", "undeclared + 1", 'open("x")', "change(value,step,2)-1"]:
            with self.assertRaises(EditError):
                self.compile([self.group[0], dict(at="A:2", expr=expr)])
        self.assertEqual(original, self.repo.files)

    def test_duplicate_site(self):
        with self.assertRaises(EditError):
            self.compile([self.group[0]] * 2)

    def test_two_file_roundtrip(self):
        plan = SimpleNamespace(parent=self.repo.files)
        proposal = self.compile(self.group)
        with self.assertRaises(ValueError):
            ui.apply(plan, "pkg/service.py", proposal["diff"])
        updated = ui.apply(plan, "pkg/service.py", proposal["diff"], coordinated=True)
        self.assertEqual(updated, self.repo.files | proposal["modules"])
        self.assertNotEqual(updated, self.repo.files)

    def test_disallow_unregistered_file(self):
        plan = SimpleNamespace(parent=self.repo.files)
        with self.assertRaises(ValueError):
            ui.apply(
                plan,
                "pkg/service.py",
                self.data["patch"].replace("arithmetic.py", "else.py"),
                coordinated=True,
            )

    def test_bad_output_counts_against_budget(self):
        async def bad(prompt):
            return None, "invalid_reply", {}

        with patch.object(agent.ctx, "spectrum", side_effect=AssertionError):
            rows, proposal, _ = asyncio.run(agent.solve(self.repo, self.ticket, self.hit, bad))
        self.assertIsNone(proposal)
        self.assertEqual([r["executed"] for r in rows], [False, False])

    def test_incomplete_run_cannot_pass(self):
        async def ask(prompt):
            return self.record["attempts"][0]["answer"], None, {}

        rows, proposal, _ = asyncio.run(
            agent.solve(self.repo, self.ticket, self.hit, ask, trace=lambda *_: None)
        )
        self.assertIsNone(proposal)
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["executed"])

    def test_same_patch_does_not_run_twice(self):
        action = self.group[0]

        async def ask(prompt):
            return dict(mode="single", fix=action, alternative=action, guard=action), None, {}

        rows, proposal, _ = asyncio.run(
            agent.solve(
                self.repo, self.ticket, self.hit, ask, trace=lambda *_: self.hit["observations"]
            )
        )
        self.assertIsNone(proposal)
        self.assertEqual([r["executed"] for r in rows], [True, False])
        self.assertEqual(rows[1]["rejections"][0], ["policy", "duplicate_ast"])

    def test_candidate_selection_is_not_free_generation(self):
        from scripts import aetheros_semantic_choice as choice

        actions = []
        for i, part in enumerate(self.group):
            actions.append(
                SimpleNamespace(
                    syntax=str(i), proposal=self.compile([part]), public=lambda p=part: p
                )
            )

        async def ask(prompt):
            self.assertEqual(prompt["schema"]["properties"]["pick"]["enum"], ["1", "2"])
            return dict(pick="2"), None, {}

        with patch.object(agent.search.fragments, "catalog", return_value=actions):
            rows, p, _ = asyncio.run(
                choice.solve(
                    self.repo, self.ticket, self.hit, ask, trace=lambda *_: self.hit["observations"]
                )
            )
        self.assertIsNone(p)
        self.assertEqual(rows[0]["selected"], [self.group[1]])
        self.assertTrue(rows[0]["executed"])

    def test_no_model_credit_for_single_option(self):
        from scripts import aetheros_semantic_choice as choice

        with patch.object(agent.search.fragments, "catalog", return_value=[object()]):
            rows, p, _ = asyncio.run(choice.solve(self.repo, self.ticket, self.hit, None))
        self.assertEqual((rows, p), ([], None))

    def test_cannot_target_outside_copy(self):
        plan = SimpleNamespace(parent=self.repo.files | {"../unknown.py": b""})
        with self.assertRaises(ValueError):
            ui.apply(
                plan,
                "pkg/service.py",
                self.data["patch"].replace("pkg/arithmetic.py", "../unknown.py"),
                coordinated=True,
            )


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        from scripts import aetheros_semantic_score as score
        from scripts import aetheros_semantic_choice as choice

        self.score = score
        self.root = EV / "choice"
        self.archive = score.read(self.root / "batch.json")
        self.checks = score.read(self.root / "checks.json")
        self.rows = self.archive["scopes"]["primary"]["tasks"]["F01"]["rows"]
        self.enterContext(patch.object(score, "agent", choice))

    def test_recount(self):
        self.assertEqual(
            self.score.recount(self.archive, self.checks),
            self.score.read(self.root / "report.json"),
        )

    def test_changed_tokens(self):
        self.rows[0]["turn"]["usage"]["total_tokens"] += 1
        with self.assertRaises(ValueError):
            self.score.recount(self.archive, self.checks)

    def test_extra_turn(self):
        self.rows.append(self.rows[0])
        with self.assertRaises(ValueError):
            self.score.recount(self.archive, self.checks)

    def test_unsubmitted_cannot_be_scored(self):
        self.checks["other"] = {}
        with self.assertRaises(ValueError):
            self.score.recount(self.archive, self.checks)
