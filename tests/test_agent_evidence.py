"""Verify public citations, per-step accounting, both Git trees and review outcomes.

Only data is read. Neither the model nor the candidate Python code is run.
"""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aetheros.effects.gateway import content_digest
from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.tasks import agent_turn
from aetheros.workbench.host import REPOSITORY_ID, sources
from aetheros.workbench.patch import digest, patch_text
from aetheros.workbench.queue import _issue
from aetheros.workspaces.files import WorkspaceEdit
from scripts.ci.github_fixture import GitHubFixture

ROOT = Path(__file__).resolve().parents[1] / "docs/evidence/r3-04"


class AgentEvidence(unittest.TestCase):
    def setUp(self):
        raw = (ROOT / "workbench.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), "8ff2ecc4d2fe22bdb78656020472410d0a55477cc1026e7c0a42f61075fb89e3")
        self.report = json.loads(raw)
        self.assertEqual(self.report["status"], "passed")
        self.assertFalse(self.report["dirty"])
        self.assertEqual(self.report["profile"], agent_turn.profile())
        self.assertEqual(self.report["model_profile"], agent_turn.local.profile())
        self.assertEqual(self.report["paid_api_calls"], 0)

    def test_artifacts_and_approvals(self):
        r = self.report
        for label, expected in r["screenshots"].items():
            self.assertEqual(sha256((ROOT / (label + ".png")).read_bytes()).hexdigest(), expected)
        trace = r["offline_traces"]["published"]
        denied = r["offline_traces"]["denied"]
        self.assertEqual((denied["receipts"], denied["dispatches"]), (1, 0))
        self.assertEqual((trace["receipts"], trace["dispatches"]), (5, 5))
        self.assertEqual(len(r["diffs"]), 2)
        self.assertEqual([x["outcome"] for x in r["development"]], ["repairable", "passed"])
        self.assertEqual(r["development"][0]["feedback_codes"], ["refund_deadline"])
        artifact = r["redacted_artifact"]
        self.assertNotIn("delivery_id", artifact)
        self.assertEqual(artifact["patch"], r["diffs"][-1])
        self.assertEqual(digest(artifact["patch"]), artifact["patch_sha256"])
        issue = _issue(artifact["issue"])
        task = PUBLIC[issue["case_id"]]
        with TemporaryDirectory() as tmp:
            repo = GitHubFixture(Path(tmp), sources(issue), repository_full_name=issue["repository"],
                                 repository_id=REPOSITORY_ID)
            self.assertEqual(repo.base_sha, artifact["base_commit"])
            for diff, row, score in zip(r["diffs"], r["agent_reviews"][:2], r["frozen_candidates"],
                                        strict=True):
                repo._git("read-tree", repo.base_sha)
                repo._git("apply", "--cached", "-", input=diff.encode())
                text = repo._git("cat-file", "blob", ":solution.py").decode()
                self.assertEqual(patch_text(task.before, text), diff)
                self.assertEqual(digest(text), score["source_sha256"])
                edit = WorkspaceEdit(task.path, digest(task.before), text)
                self.assertEqual(content_digest(edit.to_dict()), row["candidate_digest"])
            self.assertEqual(repo._git("write-tree").decode().strip(), artifact["tree"])
            self.assertEqual(digest(text), r["recheck"]["source_sha256"])
        for key, total in (("development", 4), ("independent", 6)):
            self.assertEqual(r["frozen_candidates"][0][key]["status"], "failed")
            self.assertEqual(r["frozen_candidates"][1][key]["matched"], total)
            self.assertEqual(r["recheck"][key]["matched"], total)

    def test_recompute_citations_and_counters(self):
        probe = json.loads((ROOT / "direct.json").read_bytes())
        self.assertEqual(probe["status"], "passed")
        self.assertEqual([s["action"] for s in probe["direct"]["steps"]], ["propose"])
        self.assertEqual(sha256((ROOT / "direct.png").read_bytes()).hexdigest(),
                         probe["screenshots"]["mobile-review"])
        r = self.report
        rows = r["agent_reviews"]
        self.assertEqual(rows[0]["revision"], rows[1]["revision"])
        self.assertNotEqual(rows[0]["revision"], rows[2]["revision"])
        for slug, row in zip(("refund_east", "refund_east", "refund_west"), rows, strict=True):
            case = PUBLIC[slug]
            _, index = agent_turn.snapshot(case)
            search, read, proposal = row["steps"]
            self.assertEqual([s["action"] for s in row["steps"]], ["search", "read", "propose"])
            hits = index.search(case.issue, "lexical", 3)
            self.assertEqual(search["result_digest"], content_digest({"citations": hits}))
            self.assertEqual(row["citations"], [hits[read["rank"] - 1]])
            self.assertEqual(read["result_digest"], content_digest({"citations": row["citations"]}))
            self.assertEqual(row["revision"], index.revision)
        for name, turns in (("published", rows[:2]), ("denied", rows[2:])):
            trace = r["offline_traces"][name]
            total = sum(s["usage"]["total_tokens"] for row in turns for s in row["steps"])
            self.assertEqual(trace["total_tokens"], total)
            self.assertEqual(trace["mode"], "local_agent")
        self.assertEqual([s["action"] for s in r["direct"]["steps"]], ["propose"])
        search, stop = r["missing_policy"]["steps"]
        self.assertEqual((search["count"], stop["reason"]), (0, "missing_evidence"))
        self.assertIsNone(r["missing_policy"]["candidate_digest"])
