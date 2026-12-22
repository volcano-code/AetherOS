"""Black-box recapture of the two R4-06 ledgers, without containers or provider access."""

import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.aetheros_oss_diagnosis import ROOT
from scripts import aetheros_r406_tail as tail

view = runpy.run_path(str(ROOT / "view.py"))
costs = view["costs"]


class IncidentBoundary(unittest.TestCase):
    def test_only_original_private_prefix_is_consumable(self):
        policy = tail.study.check(tail.PLAN)
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            tail.save(folder / "policy.json", policy)
            for slot in policy["schedule"][:8]:
                (folder / slot["id"]).mkdir()
            with self.assertRaisesRegex(ValueError, "prefix"):
                tail.check_prefix(folder, policy)
            with patch.object(tail.study, "fingerprint", return_value=tail.PREFIX):
                schedule = tail.check_prefix(folder, policy)
                self.assertEqual([s["id"] for s in schedule[8:]], ["C1-A", "C1-B"])
                for name in ("C1-A", "C1-B", "grading.json", "frozen.json"):
                    extra = folder / name
                    extra.touch()
                    with self.assertRaisesRegex(ValueError, "prefix"):
                        tail.check_prefix(folder, policy)
                    extra.unlink()

    def test_two_turns_before_process_exit_are_not_a_completed_decision(self):
        primary, extra = view["payload"](ROOT)["studies"]
        self.assertEqual([primary["overall"]["reached"], extra["overall"]["reached"]], [1, 10])
        r = next(row for row in extra["rows"] if row["id"] == "D2-B")
        self.assertEqual([t["stage"] for t in r["turns"]], ["search", "rank"])
        self.assertEqual((r["pending"], r["status"], r["failure"]),
                         (["decision"], "unknown", "process_interrupted"))
        self.assertFalse(r["chosen"] or r["located"] or r["applied"])
        self.assertIn(" · run ", r["citation"])
        for field in ("tokens", "calls", "elapsed_ms", "failure_wall_ms"):
            self.assertIsNone(r[field])

    def test_summary_and_inspection_are_bound_to_two_distinct_experiments(self):
        studies = costs["all_studies"](ROOT)
        rendered = view["render"]()
        page = json.loads(rendered.split('id="report" type="application/json">')[1].split("</script>")[0])
        for study, display in zip(studies, page["studies"], strict=True):
            self.assertEqual(study["summary"], display["summary"])
            self.assertEqual(study["overall"], display["overall"])
            self.assertIsNone(study["overall"]["proposal_tokens"]["total"])
        self.assertNotEqual(studies[0]["overall"], studies[1]["overall"])
        self.assertNotIn("__EVIDENCE__", rendered)

    def test_matched_cost_sample_excludes_incomplete_turns_and_never_counts_as_grades(self):
        first, extra = costs["all_studies"](ROOT)
        self.assertEqual(first["matched_costs"]["cases"], [])
        self.assertIsNone(first["matched_costs"]["arms"]["A"]["calls"])
        self.assertEqual(extra["summary"]["valid_pairs"], 0)
        self.assertEqual(extra["matched_costs"], dict(cases=["H2", "D1", "C1"], arms={
            "A": dict(calls=4, tokens=2833, elapsed_ms=237285),
            "B": dict(calls=9, tokens=2339, elapsed_ms=444895),
        }))
        self.assertEqual((extra["overall"]["confirmed_calls"], extra["overall"]["pending_markers"]),
                         (21, 3))
        self.assertEqual(extra["overall"]["confirmed"],
                         dict(prompt_tokens=7444, completion_tokens=927, total_tokens=8371, provider_ms=834509))
