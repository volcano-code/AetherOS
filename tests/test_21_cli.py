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
            ["--test-dependency", "/pack::" + "a" * 64, "--repository", "/project"],
            ["--test-dependency", "/pack::sha256:" + "3" * 63, "--repository", "/project"],
            ["--test-dependency", "/dep::" + "a" * 40],
            ["--vector-cache", "db"],
        ):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(StringIO()):
                cli.main(["demo", *self.args, *argv])
        self.assertFalse(self.state.exists())

    def test_content_pinned_bundle_and_git_dependency_are_accepted_together(self):
        flags = ["/project/code::" + "1" * 40, "/bundle/deps.json::sha256:" + "a" * 64]
        with patch.object(cli, "supervise") as supervisor:
            self.invoke(
                "demo",
                *self.args,
                "--repository",
                "/project",
                "--test-dependency",
                flags[0],
                "--test-dependency",
                flags[1],
            )
        self.assertEqual(supervisor.call_args.kwargs["test_dependencies"], flags)
