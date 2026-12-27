"""Cross-version reconstruction must preserve the originally sealed bytes."""

import ast
from contextlib import redirect_stderr
import io
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

from test_22_feedback import sample
from aetheros.workbench import repair_feedback as feedback
from scripts import aetheros_blind, aetheros_study_grade, aetheros_recovery


class ArchiveReplay(TestCase):
    def test_receipt_is_the_original_312_digest_and_rejects_changes(self):
        from scripts._r4_receipts import archived_format

        with archived_format():
            facts = sample()
            row = feedback.capture(**facts)
            self.assertEqual(
                row["receipt"], "397cd8dec4b9f4d5681d9602728f05a05c82d774d14c6214ec03ff79d69219f5"
            )
            feedback.validate(row, **facts)
            for name in ("syntax", "receipt", "program", "paths"):
                with (
                    self.subTest(field=name),
                    self.assertRaisesRegex(ValueError, "candidate execution"),
                ):
                    feedback.validate(dict(row, **{name: "0" * 64}), **facts)

    def test_recovery_cli_changes_no_global_dump_and_restores_on_error(self):
        ordinary_dump = ast.dump

        def check(*args):
            self.assertIs(ast.dump, ordinary_dump)
            self.assertEqual(
                feedback.capture(**sample())["syntax"],
                "3bc975909461ac7622efd31e6bd33cabdf20c13575a7c5ecf83514a19e4fdf42",
            )
            raise ValueError("trace mismatch")

        with (
            patch.object(sys, "argv", ["recovery", "--roots", "local"]),
            patch.object(aetheros_recovery.history, "verify", side_effect=check),
            self.assertRaisesRegex(ValueError, "trace mismatch"),
        ):
            aetheros_recovery.main()
        self.assertIs(feedback.ast, ast)

    def test_replay_reaches_both_public_checks_before_grading(self):
        from aetheros.history import study_protocol

        async def stop_at_public_replay(data, plan, batch, roots, *, execute, cache):
            self.assertTrue(execute)
            self.assertEqual(cache, Path("local.sqlite"))
            self.assertEqual(
                feedback.capture(**sample())["syntax"],
                "3bc975909461ac7622efd31e6bd33cabdf20c13575a7c5ecf83514a19e4fdf42",
            )
            raise ValueError("public request drift")
            yield

        for module, folder in ((aetheros_blind, "r4-25"), (aetheros_study_grade, "r4-22")):
            data = aetheros_study_grade.load(study_protocol.EV.parent / folder / "public.json")
            repos = sorted({row["repo"] for row in data["tickets"].values()})
            argv = ["grade", "replay", "--execute", "--cache", "local.sqlite", "--roots", *repos]
            with (
                self.subTest(folder=folder),
                patch.object(sys, "argv", argv),
                patch.object(study_protocol, "replay", stop_at_public_replay),
                self.assertRaisesRegex(ValueError, "public request drift"),
            ):
                module.main()
            self.assertIs(feedback.ast, ast)

    def test_expensive_replay_flags_cannot_be_ignored_on_other_commands(self):
        for module in (aetheros_blind, aetheros_study_grade):
            for action in ("verify", "grade", "regrade"):
                for flag in (["--execute"], ["--cache", "demo"]):
                    err = io.StringIO()
                    with (
                        self.subTest(module=module.__name__, action=action, flag=flag),
                        patch.object(sys, "argv", [module.__name__, action, *flag]),
                        redirect_stderr(err),
                        self.assertRaises(SystemExit),
                    ):
                        module.main()
                    self.assertIn("only available for replay", err.getvalue())
