"""Confirm that the separate follow-up cannot resume, duplicate or merge the primary run."""

import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import pair_followup as study, pair_score
from aetheros.history.pilot_files import _encoded
from aetheros.history.snapshot import digest
from aetheros.ledger.models import canonical_json

SCOPE = "d29954a177c0af9e34cac7f61561a8ea08caa6544fddb11348d62909edfb68bb"
FILES = {
    "src/shop/tax.py": b"def tax(amount): return amount + 1\n",
    "src/shop/title.py": b"def title(): return 'example'\n",
    "src/shop/name.py": b"def name(): return 'shop'\n",
}
TASK = study.agent.View(FILES, "0"*40, "The tax amount is wrong.", "src/shop/tax.py")


class FollowupTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.repo / "batch"
        self.enterContext(patch.object(study.base, "preflight"))
        self.enterContext(patch.object(study.agent, "view", return_value=TASK))
        self.started = 0
        self.calls = self.enterContext(patch.object(study.agent.proposal, "generate",
                                                   side_effect=self.turn))

    async def turn(self, goal, *, system):
        self.started += 1
        if self.started in (1, 4):
            raise study.AdmissionError("provider_failure")
        response = canonical_json(dict(action="stop", query="") if system == study.agent.locator.QUERY
                                  else dict(action="stop", rank="0", reason="No evidence"))
        usage = dict(prompt_tokens=5, completion_tokens=7, total_tokens=12)
        return dict(response=response, prompt_sha256=digest(goal.encode()),
                    runtime=dict(session_sha256=digest(uuid4().bytes), requests=1,
                                 cleanup_confirmed=True, termination_confirmed=True),
                    metrics=dict(usage=usage, usage_source="ollama", provider_attempts=1,
                                 live_attempts=0, provider_ms=0,
                                 local_inference=dict(response_sha256=digest(response.encode()))))

    def test_independent_errors_do_not_cancel_or_duplicate_remaining_slots(self):
        approved = asyncio.run(study.generate(self.repo, self.path, SCOPE))
        frozen, patches = study.validate(self.repo, self.path, approved)
        self.assertEqual(patches, [None]*10)
        self.assertEqual([r["slot"] for r in frozen["results"]], pair_score.schedule())
        failed = [r["slot"]["id"] for r in frozen["results"] if r.get("status") == "unknown"]
        self.assertEqual(failed, ["H1-A", "H2-A"])
        self.assertEqual(frozen["results"][-1]["proposal"]["status"], "stopped")
        with self.assertRaises(FileExistsError):
            asyncio.run(study.generate(self.repo, self.path, SCOPE))
        self.assertEqual(self.calls.await_count, 10)
        (self.path / "H1-A/failure.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "changed partial"):
            study.validate(self.repo, self.path, approved)

    def test_primary_and_followup_are_not_interchangeable(self):
        with self.assertRaises(ValueError):
            asyncio.run(study.generate(self.repo, self.path, study.PARENT_SHA))
        self.calls.assert_not_awaited()
        self.assertFalse(self.path.exists())
        approved = asyncio.run(study.generate(self.repo, self.path, SCOPE))
        frozen, _ = study.validate(self.repo, self.path, approved)
        for mutate in (lambda d: d["results"].pop(),
                       lambda d: d["results"].reverse(),
                       lambda d: d["results"][0].update(status="missing"),
                       lambda d: d["policy"]["limits"].update(retries=1),
                       lambda d: d["results"][0]["partial"].pop("failure.json")):
            wrong = deepcopy(frozen)
            mutate(wrong)
            with self.assertRaises(ValueError):
                study.reconstruct(self.repo, wrong)
        self.assertEqual(digest(_encoded(frozen)), approved)

    def test_error_bucket_does_not_publish_arbitrary_exception_text(self):
        self.assertEqual(study.classify(RuntimeError("private debug info")), "execution_error")
        self.assertEqual(study.classify(TimeoutError()), "timeout")
        try:
            raise ValueError("uncorrelated local completion")
        except ValueError:
            try:
                raise study.AdmissionError("provider_failure") from None
            except study.AdmissionError as exc:
                self.assertEqual(study.classify(exc), "completion_not_confirmed")
