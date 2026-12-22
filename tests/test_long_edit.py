"""Pure contract tests for the synthetic length probe."""

import json
import unittest

from aetheros.history import receipt_v2
from scripts import aetheros_long_edit as probe
from test_repair_v2 import simulated


class LengthTests(unittest.IsolatedAsyncioTestCase):
    async def test_complete_reply_above_previous_cap(self):
        cite, prompt = probe.request()
        block = "".join(f"if code == {i}:\n    return {label!r}\n"
                        for i, label in enumerate(probe.LABELS)) + "return 'unknown'"
        turn = await simulated(dict(action="edit", start="2", end="2", replacement=block))(
            prompt["goal"], system=prompt["system"])
        turn["metrics"]["usage"] = dict(prompt_tokens=600, completion_tokens=321, total_tokens=921)
        with self.assertRaises(ValueError):
            receipt_v2.check_turn(turn, prompt["goal"])
        detail, candidate = probe.render(dict(turn=turn), cite, prompt)
        self.assertEqual(detail["added_lines"], 37)
        self.assertEqual(candidate.count(b"if code"), 18)
        self.assertEqual(json.loads(prompt["goal"])["reply"], probe.patch_v3.REPLY)
        self.assertEqual(probe.EXPECTED[1:-2], probe.LABELS)

    def test_no_candidate_on_incomplete_response(self):
        cite, prompt = probe.request()
        detail, candidate = probe.render(dict(error=dict(category="output_truncated")), cite, prompt)
        self.assertEqual(detail, {"status": "output_truncated"})
        self.assertIsNone(candidate)
