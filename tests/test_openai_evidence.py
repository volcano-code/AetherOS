"""Check public R4-02 evidence without a private ledger, model, or container launch."""

from pathlib import Path
import unittest

from aetheros.evaluation.agent_cases import DEMOS, RULE
from aetheros.evaluation.oracle import _assess
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.tasks.agent_turn import snapshot
from aetheros.tasks.openai_smoke import micro_usd
from aetheros.testing.backend import DockerTestBackend


class RefundEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "docs/evidence/r4-02/refund.json"
        cls.report = parse_protocol_json(path.read_bytes())
        cls.case = DEMOS["refund_east"]

    def test_generation_usage_and_local_review_are_separate(self):
        r = self.report
        steps = r["steps"]
        self.assertEqual((r["mode"], r["case"]), ("live", self.case.slug))
        self.assertEqual([s["action"] for s in steps], ["search", "read", "propose"])
        self.assertEqual(r["actions"], [s["action"] for s in steps])
        self.assertEqual(r["live_attempts"], len(steps))
        self.assertLessEqual(len(steps), r["max_requests"])
        self.assertEqual(r["mcp_receipts"], 2)
        self.assertEqual(r["ranks"], [steps[1]["rank"]])
        _, index = snapshot(self.case)
        hits = index.search(self.case.issue, "lexical", 3)
        self.assertEqual(steps[1]["rank"], 1)
        self.assertEqual(hits[0]["path"], r["policy"])
        self.assertEqual(r["policy"], RULE)
        for step in steps:
            usage = step["usage"]
            inputs, outputs = usage["prompt_tokens"], usage["completion_tokens"]
            self.assertEqual(inputs + outputs, usage["total_tokens"])
            self.assertEqual(micro_usd(inputs, outputs), step["estimated_micro_usd"])
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            self.assertEqual(sum(s["usage"][key] for s in steps), r["usage"][key])
        for key in ("provider_ms", "estimated_micro_usd"):
            self.assertEqual(sum(s[key] for s in steps), r[key])
        self.assertLessEqual(r["estimated_micro_usd"], r["max_estimated_micro_usd"])
        self.assertIsNone(r["billed_cost"])
        self.assertEqual(r["review"]["model_calls"], 0)

    def test_approved_candidate_and_both_suite_versions(self):
        r = self.report
        self.assertEqual(r["candidate_digest"],
                         "60d3f45d474fc1b5952668eeda7d3ef5c27f338ad3cf8baed1b0bbfb5393096d")
        self.assertEqual(r["patch_sha256"],
                         "d42b309acb0b39b04dc1fc003d6ce7a54e672e6d52a2f0368f902d0c088e53e4")
        self.assertEqual((r["proposal_status"], r["approval"], r["status"]),
                         ("accepted", "operator_digest", "passed"))
        self.assertEqual((r["edit_dispatches"], r["test_dispatches"], r["independent_runs"]),
                         (1, 1, 1))
        backend = DockerTestBackend(r["review"]["test_image"])
        self.assertEqual(backend.digest, r["backend_digest"])
        self.assertEqual(r["review"]["network"], "none")
        self.assertIs(r["review"]["external_delivery"], False)
        self.assertIs(r["review"]["fresh_process_readback"], True)
        self.assertIs(r["cleanup_confirmed"], True)
        for suite, original in (("development", 2), ("independent", 4)):
            reference = _assess(self.case, suite, None)
            before, after = r["before"][suite], r[suite]
            for row in (before, after):
                self.assertEqual(row["suite_sha256"], reference.suite_sha256)
                self.assertEqual(row["total"], reference.total)
            self.assertEqual((before["status"], before["matched"]), ("failed", original))
            self.assertEqual((after["status"], after["matched"]), ("passed", reference.total))
