"""Cross-check the public snapshots without accessing external repositories or a model."""

from pathlib import Path
import unittest

from aetheros.history import pilot, pilot_batch, pilot_review
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.testing.backend import DockerTestBackend

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence/r4-03"


def load(name):
    return parse_protocol_json((EVIDENCE / f"{name}.json").read_bytes())


class OpenSourceEvidenceTests(unittest.TestCase):
    def test_every_stage_matches_its_protocol_budget_and_user_visible_totals(self):
        for name, passed, calls, tokens in (("symbols", 0, 4, 1391), ("retrieval", 1, 6, 2568),
                                            ("rejected", 2, 8, 3468), ("report", 3, 8, 3468)):
            report = load(name)
            frozen = report["frozen"]
            self.assertEqual(report["batch_sha256"], pilot.fingerprint(frozen))
            spec = frozen["protocol"]
            policy = (pilot_batch.recovery_policy(load("retrieval")["batch_sha256"],
                                                  legacy=name == "rejected")
                      if name in ("rejected", "report") else pilot_batch.policy(spec["version"]))
            self.assertEqual(spec, policy)
            pilot_review.check_observations(report["results"])
            counts = pilot_review.summary(frozen["proposals"], report["results"])
            self.assertEqual(counts, report["summary"])
            self.assertEqual((counts["tasks"], counts["passed"], counts["local_calls"],
                              counts["usage"]["total_tokens"], counts["paid_calls"]),
                             (3, passed, calls, tokens, 0))
            for row in frozen["proposals"]:
                self.assertLessEqual(len(row["turns"]), spec["max_turns"])
                for turn in row["turns"]:
                    self.assertEqual(turn["metrics"]["live_attempts"], 0)
                    self.assertEqual(turn["metrics"]["usage_source"], "ollama")
                    self.assertTrue(turn["runtime"]["cleanup_confirmed"])
                    self.assertEqual(pilot.digest(turn["response"].encode()),
                                     turn["metrics"]["local_inference"]["response_sha256"])

    def test_correction_and_host_fix_do_not_count_as_independent_samples(self):
        def proposals(name):
            return load(name)["frozen"]["proposals"]
        for original, rejected, final in zip(proposals("retrieval"), proposals("rejected"),
                                             proposals("report"), strict=True):
            self.assertEqual(original["turns"], final["turns"][:2])
            self.assertEqual(rejected["turns"], final["turns"])
            self.assertEqual(original["elapsed_ms"], final["elapsed_ms"])
            if original["status"] == "proposed":
                self.assertEqual(original, final)
            else:
                self.assertEqual(original["status"], "invalid_edit")
                self.assertEqual(len(final["turns"]), 3)
            if final["id"] != "humanize-320":
                self.assertEqual(rejected, final)
            else:
                self.assertEqual(rejected["status"], "invalid_edit")
                self.assertEqual(final["status"], "proposed")

    def test_same_parent_behavior_and_fresh_reapplication(self):
        stages = [load(name) for name in ("symbols", "retrieval", "rejected", "report")]
        pilot_review.check_observations([r for stage in stages for r in stage["results"]])
        final = stages[-1]
        for i, (task, outcome, totals) in enumerate(zip(pilot.TASKS, final["results"],
                                                       ((20, 12), (4, 7), (2, 5)), strict=True)):
            self.assertEqual(outcome["status"], "passed")
            self.assertNotEqual(outcome["candidate_tree"], task.tree)
            for stage in stages:
                before = stage["results"][i]["before"]
                self.assertEqual([pilot_review.equivalent(r) for r in before],
                                 [pilot_review.equivalent(r) for r in outcome["before"]])
            for old, new, clean, total in zip(outcome["before"], outcome["after"],
                                               outcome["clean"], totals, strict=True):
                self.assertLess(old["matched"], total)
                self.assertEqual((old["total"], new["matched"], new["total"]), (total,) * 3)
                self.assertEqual(new["backend_digest"], DockerTestBackend(task.image).digest)
                self.assertEqual(pilot_review.equivalent(new), pilot_review.equivalent(clean))
