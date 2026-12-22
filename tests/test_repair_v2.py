"""Pure replay of the production repair state machine. No model service or checkout."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import repair_v2 as repair, evidence_read as read
from aetheros.history.pair_agent import View
from aetheros.history.snapshot import digest

SMALL = View(
    {"src/arithmetic.py": b"def add(a, b):\n    return a - b\n",
     "src/helper.py": b"def difference(a, b):\n    return a - b\n"},
    "f"*40, "The add function should add integers. Keep the difference function unchanged.",
    "src/arithmetic.py")
PICK = dict(action="read", rank="1")
EDIT = dict(action="edit", rank="1", reason="arithmetic mismatch")
FIX = dict(action="edit", before="a - b", replacement="a + b")
BAD = dict(FIX, replacement="a - b")


def evidence(citation, code, path):
    refs, parts = read._project(citation, code)

    def dispatch(name, args):
        return read.locator.invoke(refs.index, name, args), dict(
            effect_id=str(uuid4()), action_sha256="sha256:"+"7"*64, elapsed_ns=123)

    return read._exchange(refs, parts, dispatch)


def simulated(*answers):
    seq = iter(answers)

    async def generate(goal, *, system):
        data = next(seq)
        if isinstance(data, Exception):
            raise data
        answer = json.dumps(data)
        return dict(prompt_sha256=digest(goal.encode()), response=answer, metrics=dict(
            usage_source="ollama", usage=dict(prompt_tokens=50, completion_tokens=35, total_tokens=85),
            live_attempts=0, provider_attempts=1, estimated_micro_usd=None, billed_cost=None,
            price_basis=None, provider_ms=0, local_inference=dict(ollama_version="0.0.1", elapsed_ns=42,
                response_sha256=digest(answer.encode()), done_reason="stop")),
            runtime=dict(requests=1, termination_confirmed=True, cleanup_confirmed=True,
                         session_sha256=digest(str(uuid4()).encode())))

    return generate


class RepairTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, arm, answers):
        with TemporaryDirectory() as directory, patch.object(read, "read", side_effect=evidence), \
                patch.object(repair.receipt_v2, "generate", simulated(*answers)):
            root = Path(directory) / "session"
            result = await repair.run(SMALL, arm, root)
            self.assertEqual(len(list(root.glob("*.started"))), len(result["events"]))
            with self.assertRaises(FileExistsError):
                await repair.run(SMALL, arm, root)
            return result

    async def test_two_reads_one_correction_and_no_answer_leakage(self):
        row = await self.collect("B", [
            dict(PICK, rank="2"), dict(action="read", rank="1.0", reason="wrong helper"),
            EDIT, BAD, FIX])
        proposal = row["proposal"]
        self.assertEqual((proposal["status"], proposal["refusals"]), ("proposed", ["no_change"]))
        self.assertEqual([e["stage"] for e in row["events"]],
                         ["pick", "read", "inspect", "read", "inspect", "edit", "correct"])
        seen = set()
        _, diff = repair.replay(SMALL, "B", row["events"], seen)
        self.assertIn(b"+    return a + b", diff)
        with self.assertRaisesRegex(ValueError, "reuse"):
            repair.replay(SMALL, "B", row["events"], seen)
        first = next(repair.plan(SMALL, "B"))
        self.assertNotIn("writable", first["goal"])
        self.assertNotIn("a - b", first["goal"])
        self.assertNotIn("a + b", first["goal"])

    async def test_stop_off_scope_no_corrected_baseline_and_repeated_invalid(self):
        for arm, answers, state in [
            ("A", [PICK, BAD], "invalid"),
            ("B", [PICK, EDIT, BAD, BAD], "invalid"),
            ("B", [dict(PICK, rank="2"), dict(EDIT, rank="2")], "off_scope"),
            ("B", [dict(PICK, rank="-1")], "invalid_rank"),
            ("B", [PICK, dict(action="read", rank="1", reason="again")], "invalid_decision"),
            ("B", [PICK, dict(action="stop", rank="0", reason="uncertain")], "stopped"),
        ]:
            with self.subTest(state=state):
                result = await self.collect(arm, answers)
                self.assertEqual(result["proposal"]["status"], state)
                self.assertIsNone(result["proposal"]["patch_sha256"])

    async def test_truncation_allows_one_correction_only_after_cleanup(self):
        for cleanup in (True, False):
            error = repair.receipt_v2.ReceiptError("output_truncated",
                    dict(prompt_tokens=1, completion_tokens=256, total_tokens=257))
            error.runtime = dict(cleanup_confirmed=cleanup, termination_confirmed=True)
            row = await self.collect("B", [PICK, EDIT, error, FIX])
            self.assertEqual(row["proposal"]["status"], "proposed" if cleanup else "unknown")
            self.assertEqual(row["events"][-1]["stage"], "correct" if cleanup else "edit")

    async def test_tampered_reads_and_extra_events_rejected(self):
        row = await self.collect("B", [PICK, EDIT, FIX])
        for key in ("result_sha256", "args_sha256"):
            transcript = deepcopy(row["events"])
            transcript[1]["proof"][0][key] = "c"*64
            with self.assertRaises(ValueError):
                repair.replay(SMALL, "B", transcript, set())
        for transcript in (row["events"][:-1], row["events"]*2):
            with self.assertRaises(ValueError):
                repair.replay(SMALL, "B", transcript, set())

    def test_mcp_two_chunk_payload_and_oversized_or_stale_evidence(self):
        text = "a"*1024
        cite = dict(sha256=digest(text.encode()))
        proof = evidence(cite, text, None)
        self.assertEqual(len(proof), 3)
        read.verify(cite, text, proof, set())
        for bad in (text+"a", text[:-1]):
            with self.assertRaises(ValueError):
                read.verify(cite, bad, proof, set())
