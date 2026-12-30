"""Local R5-04 gates. No model, Git history, container or server required."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import aetheros_unified as app


class UnifiedTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ticket = self.root / "ticket"
        self.ticket.write_text('{"issue":"example"}')
        self.config = self.root / "config"
        self.cfg = dict(ticket=str(self.ticket), output=str(self.root), contract={"rows": [[2]]})
        self.config.write_text(json.dumps(self.cfg))
        self.job = app.Session(self.config)
        self.propose = self.mock(
            "propose",
            ({"status": "review", "digest": app.engine.fingerprint({}), "patch": "mock"}, "change"),
        )
        self.check = self.mock("check", dict(passed=True, total=1, suite="s"))

    def mock(self, name, value):
        ctx = patch.object(app, name, return_value=value)
        self.addCleanup(ctx.stop)
        return ctx.start()

    def test_no_implicit_approval(self):
        for action in ["public", "independent", "export"]:
            with self.assertRaises(ValueError):
                self.job.step(action)
        self.job.step("propose")
        with self.assertRaises(ValueError):
            self.job.step("independent")
        self.job.step("reject")
        with self.assertRaises(ValueError):
            self.job.step("public")
        self.check.assert_not_called()

    def test_approval_bound_to_public_and_private(self):
        self.job.step("propose")
        self.ticket.write_text('{"issue":"changed"}')
        with self.assertRaises(ValueError):
            self.job.step("public")
        self.ticket.write_text('{"issue":"example"}')
        self.job.step("public")
        self.cfg["contract"]["rows"] = [[3]]
        self.config.write_text(json.dumps(self.cfg))
        with self.assertRaises(ValueError):
            self.job.step("independent")

    def test_changed_patch(self):
        self.job.step("propose")
        self.propose.return_value = ({"status": "review"}, "other")
        with self.assertRaises(ValueError):
            self.job.step("public")
        self.check.assert_not_called()

    def test_public_fail(self):
        self.check.return_value = dict(passed=False, total=1)
        self.job.step("propose")
        self.job.step("public")
        with self.assertRaises(ValueError):
            self.job.step("independent")

    def test_private_fail(self):
        self.job.step("propose")
        self.job.step("public")
        self.check.return_value = dict(passed=False, total=1)
        self.job.step("independent")
        with self.assertRaises(ValueError):
            self.job.step("export")
        self.assertFalse((self.root / "delivery.json").exists())

    def test_success_replay_and_corruption(self):
        (self.root / "evidence.json").write_text("{}")
        for op in ("propose", "public", "independent", "export", "rollback"):
            self.job.step(op)
        self.assertEqual(self.job.state, "restored")
        (self.root / "delivery.json").write_text("{}")
        with self.assertRaises(ValueError):
            app.replay(self.job, self.job.checksum)

    def test_batch_preserves_missing_and_never_exports(self):
        self.config.write_text(json.dumps([{}, self.cfg]))
        r = app.batch(self.config, True)
        self.assertEqual([a["state"] for a in r["results"]], ["blocked", "verified"])
        self.assertEqual(r["total"], 2)
        self.assertFalse((self.root / "delivery.json").exists())

    def test_duplicate_private_inputs(self):
        self.ticket.write_text('{"examples":[{"args":[2]}]}')
        self.cfg["contract"]["after"] = [["value", 1]]
        with self.assertRaises(ValueError):
            real_check(self.cfg, "diff", True)


real_check = app.check
