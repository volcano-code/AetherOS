"""Offline consistency checks for the two public browser paths. No inference or Docker."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aetheros.evaluation import TASKS
from aetheros.integrations.hermes import local_qwen
from aetheros.workbench.host import REPOSITORY_ID, sources
from aetheros.workbench.patch import digest, patch_text
from aetheros.workbench.queue import _issue
from aetheros.workbench.worker import LOCAL
from scripts import aetheros_qwen_probe as probe
from scripts.ci.github_fixture import GitHubFixture

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence/r3-02"


class LocalEvidence(unittest.TestCase):
    def test_browser_counts_and_redacted_delivery_tree(self):
        raw = (EVIDENCE / "workbench.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(),
                         "1f09d70771d6248cea1b73d17921e82e5591c32555f37860b554a2ccaa13500d")
        report = json.loads(raw)
        self.assertFalse(report["dirty"])
        self.assertEqual(report["system_prompt"], LOCAL.system_prompt)
        self.assertEqual(report["provider"], "local_qwen")
        self.assertEqual(report["acceptance"], "accepted_by_browser_fixture")
        self.assertEqual(report["screenshots"]["round-1-review"],
                         sha256((EVIDENCE / "review.png").read_bytes()).hexdigest())
        for name, counts in (("published", (3, 3)), ("denied", (1, 0))):
            trace = report["offline_traces"][name]
            self.assertEqual(trace["mode"], "local_qwen")
            row, = trace["rounds"]
            self.assertEqual((trace["receipts"], trace["dispatches"]), counts)
            self.assertEqual((len(row["actions"]), sum(a["dispatched"] for a in row["actions"])), counts)
            self.assertEqual(row["proposal"]["status"], "accepted")
        bundle = report["redacted_artifact"]
        self.assertNotIn("delivery_id", bundle)
        self.assertEqual(bundle["manifest_sha256"], local_qwen.q.PIN)
        self.assertEqual(report["offline_traces"]["published"]["total_tokens"],
                         bundle["generation"]["usage"]["total_tokens"])
        self.assertEqual(digest(bundle["patch"]), bundle["patch_sha256"])
        issue = _issue(bundle["issue"])
        with TemporaryDirectory() as tmp:
            repo = GitHubFixture(Path(tmp), sources(issue), repository_full_name=issue["repository"],
                                 repository_id=REPOSITORY_ID)
            self.assertEqual(repo.base_sha, bundle["base_commit"])
            repo._git("read-tree", repo.base_sha)
            repo._git("apply", "--cached", "-", input=bundle["patch"].encode())
            self.assertEqual(repo._git("write-tree").decode().strip(), bundle["tree"])
            text = repo._git("cat-file", "blob", ":solution.py").decode()
            self.assertEqual(patch_text(TASKS["config"].before, text), bundle["patch"])
            self.assertEqual(digest(text), report["recheck"]["source_sha256"])
        for suite, expected in (("development", 3), ("independent", 5)):
            result = report["recheck"][suite]
            self.assertEqual((result["status"], result["matched"], result["total"]),
                             ("passed", expected, expected))

    def test_model_configuration_and_probe_receipts(self):
        data = json.loads((EVIDENCE / "probes.json").read_bytes())
        self.assertEqual(data["profile"], local_qwen.profile())
        self.assertEqual((data["paid_calls"], data["tool_executions"]), (0, 0))
        for row, request in zip(data["rows"], (probe.example(2), probe.example(3), probe.selection()),
                                strict=True):
            self.assertTrue(row["passed"])
            self.assertEqual(row["request_sha256"], digest(local_qwen.canonical_json(request)))
            usage = row["usage"]
            self.assertEqual(usage["total_tokens"], usage["prompt_tokens"] + usage["completion_tokens"])
