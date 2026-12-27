"""Dependency and cache paths are host options only and never accepted in a browser form."""

import contextlib
from io import StringIO
from unittest import TestCase
from unittest.mock import patch
import test_workbench_cli as workbench
from scripts import aetheros_workbench as cli


class Options(TestCase):
    setUp = workbench.HostCommands.setUp
    invoke = workbench.HostCommands.invoke

    def test_cache_and_pinned_test_dependency_reach_the_server(self):
        dep = "/local/library folder::" + "a" * 40
        cache = self.folder / "private.sqlite"
        with patch.object(cli, "supervise") as supervisor:
            self.invoke(
                "demo",
                *self.args,
                "--repository",
                "/trusted/project",
                "--test-dependency",
                dep,
                "--vector-cache",
                str(cache),
            )
            self.assertEqual(supervisor.call_args.kwargs["test_dependencies"], [dep])
            self.assertEqual(supervisor.call_args.kwargs["vector_cache"], cache)

    def test_no_ambient_dependency_resolution(self):
        for argv in (
            ["--test-dependency", "bad", "--repository", "/project"],
            ["--test-dependency", "/dep::" + "a" * 40],
            ["--vector-cache", "db"],
        ):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(StringIO()):
                cli.main(["demo", *self.args, *argv])
        self.assertFalse(self.state.exists())
