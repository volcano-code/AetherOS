"""Trial scheduling and control validation. No participant data, browser, or Docker needed."""

from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from scripts import aetheros_trial_ready as ready
from scripts.aetheros_trial_summary import summarize


class TrialReadyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.controls = json.loads((ready.EVIDENCE / "r4-02/controls.json").read_bytes())
        cls.by_card = {row["card"]: row for row in cls.controls["runs"]}

    def test_unused_private_kit_retains_no_observations_or_expected_decisions(self):
        with TemporaryDirectory() as folder:
            kit = Path(folder) / "unused"
            self.assertEqual(ready.main(["prepare", str(kit)]), 0)
            self.assertEqual(kit.stat().st_mode & 0o777, 0o700)
            self.assertEqual({p.name for p in kit.iterdir()},
                             {"A.md", "B.md", "consent.md", "observations.csv"})
            for path in kit.iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            for card in "AB":
                self.assertEqual((kit / f"{card}.md").read_text(), ready.card_text(card))
            with (kit / "observations.csv").open(encoding="utf-8-sig", newline="") as data:
                result = summarize(data, public=True)
            self.assertEqual(result, json.loads((ready.EVIDENCE / "r4-02/round1.json").read_bytes()))

    def test_no_reuse_or_creation_in_checkout_including_symlink(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            linked = root / "other"
            linked.symlink_to(ready.ROOT, target_is_directory=True)
            sentinel = root / "observations.csv"
            sentinel.write_text("KEEP_LOCAL")
            for name in [root, linked / "unused"]:
                with redirect_stderr(io.StringIO()) as errors:
                    self.assertEqual(ready.main(["prepare", str(name)]), 2)
                self.assertNotIn(folder, errors.getvalue())
                self.assertNotIn("KEEP_LOCAL", errors.getvalue())
            self.assertEqual(sentinel.read_text(), "KEEP_LOCAL")

    def test_one_prompt_per_manual_session_with_no_automated_decision(self):
        for seat, order in enumerate(("AB", "BA", "AB"), 1):
            for turn, card in enumerate(order, 1):
                args = Namespace(mode="session", seat=seat, turn=turn)
                session = Mock()
                output = io.StringIO()
                with redirect_stdout(output):
                    ready.run(args, None, session)
                session.assert_called_once_with(args, None)
                text = output.getvalue()
                self.assertIn(f"卡 {card}", text)
                self.assertIn("#13" if card == "A" else "#14", text)
                self.assertNotIn("#14" if card == "A" else "#13", text)
                for hidden in ("4/5", "6/6", "首个写入决定", "错误候选", "现场生成", "candidate"):
                    self.assertNotIn(hidden, text)

    def test_all_six_browser_checks_match_the_saved_rehearsal(self):
        saved = json.loads((ready.EVIDENCE / "r4-03/trial/check.json").read_bytes())
        args = Namespace(mode="check", image_id=saved["image"], test_image_id=saved["test_image"])
        session = Mock(side_effect=lambda a, b, card: self.by_card[card])
        self.assertEqual(ready.rehearse(args, None, session), saved)
        self.assertEqual([call.args[2] for call in session.call_args_list], list("ABBAAB"))
        self.assertEqual((saved["participants"], saved["model_calls"]), (0, 0))
        self.assertNotIn("candidate_sha256", str(saved))

    def test_control_drift_prevents_a_pass_without_echoing_any_partial_results(self):
        args = Namespace(mode="check", image_id="image", test_image_id="tests")
        for change in (dict(empty_start=False), dict(revoked=False), dict(removed=False),
                       dict(dispatches=1), dict(candidate_sha256="different"), dict(extra="local")):
            session = Mock(side_effect=[self.by_card[c] for c in "ABBA"] + [
                dict(self.by_card["A"], **change)])
            with redirect_stdout(io.StringIO()) as output, self.assertRaises(ValueError):
                ready.run(args, None, session)
            self.assertEqual(output.getvalue(), "")

    def test_no_agent_mode_or_silent_session_selection(self):
        flags = ["--hermes-python", "python", "--test-image-id", "test", "--image-id", "image"]
        for args in (["check", "--agent"], ["session"], ["session", "--seat", "4", "--turn", "1"],
                     ["session", "--seat", "1", "--turn", "0"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                ready.main(args + flags)
            self.assertEqual(error.exception.code, 2)
