"""R4-08 workflow tests with a scripted model and MCP simulator."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import function_search, repair_v3 as a
from test_repair_v2 import EDIT, FIX, PICK, SMALL, evidence, simulated

OK = dict(action="edit", start="2", end="2", replacement="return a + b")
BAD = dict(OK, start="20", end="20")


class RepairTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "attempt"
        for mock in (
            patch.object(a.search_v3, "precompute", return_value=dict(elapsed_ms=0)),
            patch.object(a.search_v3, "replay", return_value=function_search.search(
                SMALL.files, SMALL.revision, SMALL.issue, k=3, hybrid=True)),
            patch.object(a.evidence_read, "read", side_effect=evidence),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    async def collect(self, *answers, where=None):
        with patch.object(a.receipt_v2, "generate", simulated(PICK, EDIT)), \
                patch.object(a.edit_turn, "generate", simulated(*answers)):
            return await a.run(SMALL, "B", where or self.path)

    async def test_control_is_exact_old_agent_and_cannot_use_encoder(self):
        with patch.object(a.receipt_v2, "generate", simulated(PICK, EDIT, FIX)):
            row = await a.run(SMALL, "A", self.path)
        self.assertEqual(row["proposal"], a.old.replay(SMALL, "B", row["events"], set())[0])
        a.search_v3.precompute.assert_not_called()
        with self.assertRaisesRegex(ValueError, "control"):
            a.replay(SMALL, "A", {}, row["events"], set())

    async def test_correct_with_diagnosis_and_feedback(self):
        row = await self.collect(BAD, OK)
        self.assertEqual(row["proposal"]["status"], "proposed")
        self.assertEqual(row["proposal"]["refusals"], ["line_range"])
        self.assertTrue((self.path / "encoding.started").is_file())
        with self.assertRaises(FileExistsError):
            await self.collect(BAD)
        flow = a.plan(SMALL, "B", {})
        next(flow)
        for e in row["events"][:-1]:
            request = flow.send(e)
        goal = json.loads(request["goal"])
        self.assertIn("2|    return", goal["evidence"]["code"])
        self.assertEqual(goal["diagnosis"], EDIT["reason"])
        self.assertEqual(goal["feedback"], a.patch_v3.feedback("line_range"))
        self.assertEqual(request["stage"], "correct")
        tamper = deepcopy(row["events"])
        tamper[-1]["input_sha256"] = "1"*64
        with self.assertRaises(ValueError):
            a.replay(SMALL, "B", {}, tamper, set())

    async def test_repeat_even_with_new_margin_is_final(self):
        result = await self.collect(BAD, dict(BAD, replacement="    return a + b"))
        self.assertEqual(result["proposal"]["refusals"], ["line_range", "duplicate_edit"])
        self.assertEqual(result["proposal"]["status"], "invalid")
        self.assertIsNone(result["proposal"]["candidate_sha256"])

    async def test_extended_cap_and_incomplete_cleanup(self):
        for clean in (True, False):
            failure = a.receipt_v2.ReceiptError("output_truncated",
                      dict(prompt_tokens=30, completion_tokens=384, total_tokens=414))
            failure.runtime = dict(termination_confirmed=True, cleanup_confirmed=clean)
            row = await self.collect(failure, OK, where=self.path.with_name(str(clean)))
            self.assertEqual(row["proposal"]["status"], "proposed" if clean else "unknown")
            self.assertEqual(row["events"][-1]["stage"], "correct" if clean else "edit")

    async def test_double_read_and_long_complete_replacement(self):
        change = dict(OK, replacement="x = a\n" + "x = x + 0\n"*16 + "return x + b")
        with patch.object(a.receipt_v2, "generate", simulated(dict(PICK, rank="2"),
                          dict(PICK, reason="wrong helper"), EDIT)), \
                patch.object(a.edit_turn, "generate", simulated(change)):
            row = await a.run(SMALL, "B", self.path)
        self.assertEqual(row["proposal"]["reads"], [2, 1])
        self.assertEqual(row["proposal"]["status"], "proposed")
        _, patch_bytes = a.replay(SMALL, "B", {}, row["events"], set())
        self.assertEqual(patch_bytes.count(b"+    x = x + 0"), 16)
        row["events"][-1]["turn"]["metrics"]["usage"] = dict(
            prompt_tokens=50, completion_tokens=385, total_tokens=435)
        with self.assertRaises(ValueError):
            a.replay(SMALL, "B", {}, row["events"], set())
