"""Repository localization regression tests. No Docker, repository objects, or credentials."""

import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import locator
from aetheros.history.snapshot import digest
from aetheros.ledger.models import canonical_json
from aetheros.retrieval.protocol import invoke

ISSUE = "The refund policy incorrectly counts partial days."
PARENT = "a" * 40
FILES = {"src/shop/ops.py": b"def quote(): return 9\n",
         "src/shop/items.py": b"class Item:\n    def available(self): return False\n",
         "src/shop/dates.py": b"def refund(t):\n    return t // 24 > 7\n"}
READ = dict(action="read", rank="1.0")
SEARCH = dict(action="search", query="refund")
SELECT = dict(action="select", reason="Rounding loses fractional hours.")


def fixture(goal, reply):
    response = canonical_json(reply)
    return dict(response=response, prompt_sha256=digest(goal.encode()),
                metrics=dict(usage=dict(prompt_tokens=23, completion_tokens=9, total_tokens=32),
                             local_inference=dict(response_sha256=digest(response.encode())),
                             provider_ms=1, live_attempts=0, provider_attempts=1,
                             usage_source="ollama"),
                runtime=dict(requests=1, termination_confirmed=True, cleanup_confirmed=True))


def simulate(*answers, files=FILES, revision=PARENT):
    refs = locator.References(files, revision)

    def direct(name, args):
        return invoke(refs.index, name, args), dict(effect_id=str(uuid4()),
                                                  action_sha256="sha256:" + "0"*64, elapsed_ns=1)

    plan = locator._plan(refs, ISSUE, direct)
    goal, _ = next(plan)
    for answer in answers:
        try:
            goal, _ = plan.send(fixture(goal, answer))
        except StopIteration as end:
            return end.value
    raise ValueError("missing fixture")


class LocatorTests(unittest.TestCase):
    def test_select_one_verified_file_and_check_scope_separately(self):
        report = simulate(SEARCH, READ, SELECT)
        path = "src/shop/dates.py"
        self.assertTrue(locator.is_allowed(report, FILES, PARENT, ISSUE, path))
        self.assertFalse(locator.is_allowed(report, FILES, PARENT, ISSUE, "src/shop/items.py"))
        self.assertEqual(report["citation"]["sha256"], digest(FILES[path].strip()))
        self.assertEqual(report["steps"][1]["rank"], 1)
        self.assertEqual(report["usage"]["total_tokens"], 96)
        self.assertEqual(json.loads(locator.query_goal(ISSUE))["issue"], ISSUE)
        self.assertNotIn(path, locator.query_goal(ISSUE))

    def test_absent_matches_and_explicit_abstention(self):
        options = [(dict(action="stop", query=""),),
                   (dict(action="search", query="unrelated"),),
                   (SEARCH, dict(action="stop", rank="0")),
                   (SEARCH, READ, dict(action="stop", reason="No evidence."))]
        for answers in options:
            report = simulate(*answers)
            self.assertEqual(report["status"], "stopped")
            self.assertIsNone(report["citation"])
            self.assertFalse(locator.is_allowed(report, FILES, PARENT, ISSUE, "src/shop/dates.py"))

    def test_out_of_range_or_extra_authority_never_reaches_read(self):
        for rank in ("1.1", "-1", "1e0", "0", "2", "001", True, 1):
            with self.assertRaisesRegex(ValueError, "rank|output"):
                simulate(SEARCH, dict(READ, rank=rank))
        for bad in (dict(READ, path="other.py"), dict(action="select", rank="1")):
            with self.assertRaisesRegex(ValueError, "rank|output"):
                simulate(SEARCH, bad)
        with self.assertRaisesRegex(ValueError, "search"):
            simulate(dict(action="search", query="../another.py"))

    def test_verify_rebinds_prompt_revision_effects_and_results(self):
        original = simulate(SEARCH, READ, SELECT)
        for source, revision, issue in [(dict(FILES, extra=b"def f(): pass"), PARENT, ISSUE),
                                        ({**FILES, "src/shop/ops.py": b"def quote(): return 8\n"},
                                         PARENT, ISSUE),
                                        (FILES, PARENT, ISSUE + "?"), (FILES, "b" * 40, ISSUE)]:
            with self.assertRaises(ValueError):
                locator.verify(original, source, revision, issue)
        for mutate in (lambda r: r["steps"][1].update(rank=2),
                       lambda r: r["steps"][1]["mcp"].update(result_sha256="0"*64),
                       lambda r: r["steps"][1]["mcp"].update(effect_id=r["steps"][0]["mcp"]["effect_id"]),
                       lambda r: r["citation"].update(path="src/shop/items.py"),
                       lambda r: r["steps"][0]["turn"]["metrics"].update(live_attempts=1),
                       lambda r: r["steps"].pop(), lambda r: r["steps"].append({})):
            damaged = deepcopy(original)
            mutate(damaged)
            with self.assertRaises(ValueError):
                locator.verify(damaged, FILES, PARENT, ISSUE)

    def test_test_and_validation_paths_not_indexed(self):
        for path in ("tests/demo.py", "src/pkg/testing.py", "src/pkg/test_tools.py",
                     "oracle.py", ".env", "../lookup.py", "src/pkg/holdout.py"):
            with self.assertRaises(ValueError):
                locator.References({**FILES, path: FILES["src/shop/ops.py"]}, PARENT)
        with self.assertRaises(ValueError):
            locator.References(dict(list(FILES.items())[:2]), PARENT)
        with self.assertRaises(ValueError):
            locator.References({**FILES, "src/shop/dates.py": b"pass"}, PARENT)

    def test_large_module_focus_and_bound_class_method(self):
        large = "".join(f"    def value{i}(self):\n        return '{'x'*130}'\n"
                        for i in range(950))
        files = {**FILES, "src/shop/large.py":
                 ("class Big:\n" + large + "    def espresso(self): return 1\n").encode()}
        self.assertGreater(len(files["src/shop/large.py"]), 134 * 1024)
        report = simulate(dict(SEARCH, query="espresso"), READ, SELECT, files=files)
        self.assertEqual(report["citation"]["symbol"], "Big.espresso")
        self.assertLess(report["steps"][0]["indexed"], report["steps"][0]["available"])
        self.assertTrue(locator.is_allowed(report, files, PARENT, ISSUE, "src/shop/large.py"))

    def test_unconfirmed_generation_preserves_start_marker_cannot_restart(self):
        with TemporaryDirectory() as folder, patch.object(locator.proposal, "generate",
                                                         side_effect=TimeoutError) as model:
            state = Path(folder) / "control"
            with self.assertRaises(TimeoutError):
                asyncio.run(locator.locate(FILES, PARENT, ISSUE, state=state))
            self.assertTrue((state / "turn-1.started").is_file())
            self.assertFalse((state / "report.json").exists())
            with self.assertRaises(FileExistsError):
                asyncio.run(locator.locate(FILES, PARENT, ISSUE, state=state))
            model.assert_awaited_once()


    def test_local_readback_requires_actual_settled_effects(self):
        with TemporaryDirectory() as folder:
            state = Path(folder)
            report = simulate(SEARCH, READ, SELECT)
            first = report["steps"][0]["turn"]
            (state / "turn-1.started").write_text(first["prompt_sha256"])
            (state / "turn-1.json").write_text(canonical_json(first))
            with self.assertRaisesRegex(ValueError, "unsettled"):
                locator.check_local(report, state)
            (state / "turn-1.started").write_text("0" * 64)
            with self.assertRaisesRegex(ValueError, "changed model evidence"):
                locator.check_local(report, state)

    def test_no_hits_do_not_trigger_second_inference_or_a_read(self):
        from scripts.aetheros_locate import NEUTRAL
        report = simulate(SEARCH, files=NEUTRAL)
        self.assertEqual(report["reason"], "no_matches")
        self.assertEqual(report["steps"][0]["matches"], [])
        self.assertEqual(len(report["steps"]), 1)
        self.assertFalse(locator.is_allowed(report, NEUTRAL, PARENT, ISSUE, "src/shop/tax.py"))

    def test_read_refuses_changes_in_mcp_source(self):
        refs = locator.References(FILES, PARENT)
        refs.focus("refund")
        hit = refs.index.search("refund", "lexical", 3)[0]
        for modified in [dict(hit, text="other"), dict(hit, sha256="0"*64),
                         dict(hit, revision="0"*64)]:
            with self.assertRaisesRegex(ValueError, "unbound source"):
                refs.source(modified)


    def test_offline_reports_preserve_v1_failure_and_unique_model_calls(self):
        from scripts.aetheros_locate import guard, load, totals
        folder = Path(__file__).resolve().parents[1] / "docs/evidence/r4-04/locate"
        dev = load(folder, "development")
        turns = [turn for row in dev for turn in row["turns"]]
        self.assertEqual(totals(turns), dict(calls=5, tokens=822))
        full = load(folder, "full")
        guard(turns[0], full["issue"], frozen=load(folder, "guard"))
        missing = load(folder, "missing")
        self.assertEqual(full["citation"]["symbol"], "fractional")
        self.assertIsNone(missing["citation"])
        self.assertEqual(missing["status"], "stopped")
        self.assertEqual(load(folder, "initial-missing")["status"], "selected")
        for name in ("initial-full", "initial-missing", "full", "missing"):
            steps = load(folder, name)["steps"]
            self.assertEqual([s["action"] for s in steps[:2]], ["search", "read"])
            turns.extend(s["turn"] for s in steps)
        self.assertEqual(totals(turns), dict(calls=17, tokens=3719))
        with self.assertRaises(ValueError):
            totals(turns + [turns[0]])
