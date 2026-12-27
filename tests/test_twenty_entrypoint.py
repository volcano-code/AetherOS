"""Exercise dispatch without starting any inference or repository runner."""

from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from aetheros.workbench import linked_jobs, long_agent
from scripts import aetheros_twenty as cli


class Entrypoint(TestCase):
    def setUp(self):
        runner = mock.patch.object(
            long_agent, "transport", side_effect=AssertionError("unexpected inference")
        )
        runner.start()
        self.addCleanup(runner.stop)

    def invoke(self, *args):
        with mock.patch("sys.argv", ["aetheros_twenty.py", *args]):
            return cli.main()

    def test_default_matches_both_interfaces_with_explicit_independent_override(self):
        with (
            mock.patch.object(cli, "smoke") as smoke,
            mock.patch.object(cli.Repository, "open") as op,
            mock.patch.object(cli, "evaluate") as evaluate,
        ):
            for mode in ("expression", "compact", "guided"):
                with mock.patch.object(linked_jobs, "PREFERRED_POLICY", mode):
                    for selected in (None, "primary", "compact", "guided"):
                        args = ("--scope", selected) if selected else ()
                        flags = dict(
                            compact=(selected or mode) == "compact",
                            guided=(selected or mode) == "guided",
                        )
                        self.invoke("smoke", "--output", "trial", *args)
                        smoke.assert_called_with(Path("trial"), **flags)
                        self.invoke(
                            "evaluate", "repo", "--output", "report", "--ticket", "request", *args
                        )
                        evaluate.assert_called_with(
                            op.return_value, Path("request"), Path("report"), **flags
                        )

    def test_public_evaluation_rejects_grading_fields_or_existing_output_before_inference(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "ticket.json"
            path.write_text('{"issue":"x","examples":[],"hidden":[]}')
            with self.assertRaisesRegex(ValueError, "public ticket"):
                cli.evaluate(None, path, Path(tmp) / "answer.json", guided=True)
            with self.assertRaisesRegex(ValueError, "new output"):
                cli.evaluate(None, path, path, compact=True)
            with self.assertRaisesRegex(ValueError, "choose one"):
                cli.evaluate(None, path, path, compact=True, guided=True)

    def test_diagnostic_is_not_a_public_or_compared_policy(self):
        for mode in ("register", "compare", "evaluate", "smoke", "check", "verify", "replay"):
            with (
                self.subTest(mode=mode),
                redirect_stderr(StringIO()),
                self.assertRaises(SystemExit) as e,
            ):
                self.invoke(mode, "--scope", "diagnostic")
            self.assertEqual(e.exception.code, 2)

    def test_full_verification_must_include_all_supplements(self):
        for scope in cli.SUPPLEMENTS:
            for mode in ("check", "replay", "verify", "regression"):
                with (
                    self.subTest(scope=scope, mode=mode),
                    redirect_stderr(StringIO()),
                    self.assertRaises(SystemExit) as e,
                ):
                    self.invoke(mode, "--scope", scope)
                self.assertEqual(e.exception.code, 2)

    def test_smoke_refusal_stays_a_machine_readable_failure(self):
        from scripts import aetheros_linked_smoke as fixture

        with (
            TemporaryDirectory() as d,
            mock.patch.object(fixture, "exercise", return_value={}),
            mock.patch.object(cli.Repository, "open"),
            mock.patch.object(cli, "evaluate"),
            mock.patch.object(
                cli, "observed_smoke", return_value={"matched": True, "passed": False}
            ) as observe,
        ):
            folder = Path(d) / "synthetic"
            result = cli.smoke(folder, guided=True)
            observe.assert_called_once_with(folder, False, guided=True)
            self.assertFalse(result["passed"])
            with self.assertRaises(FileExistsError):
                cli.smoke(folder, guided=True)
