"""Dependency and cache paths are host options only and never accepted in a browser form."""

import contextlib
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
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


class ProjectFiles(TestCase):
    def test_preflight_tracks_every_worker_mounted_for_local_projects(self):
        from aetheros.history import eleven_model, fourteen_model, search_v3
        from aetheros.workbench import vector_index

        model = (eleven_model.local.WORKER, eleven_model.WORKER, fourteen_model.WORKER)
        expected = set(search_v3.WORKERS) | set(vector_index.WORKERS)
        expected.update(p.relative_to(cli.ROOT).as_posix() for p in model)
        self.assertEqual(set(cli.PROJECT_WORKERS), expected)

    def test_check_never_starts_a_server_or_needs_login(self):
        from scripts.ci import build_retrieval

        expected = build_retrieval.source_digest()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (*cli.PROJECT_WORKERS, *build_retrieval.SOURCES):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes((cli.ROOT / name).read_bytes())
                path.chmod(0o644 if name in cli.PROJECT_WORKERS else 0o600)
            with (
                patch.object(cli, "ROOT", root),
                patch.object(build_retrieval, "ROOT", root),
                patch.object(cli, "provision", side_effect=AssertionError),
                patch.object(cli, "supervise", side_effect=AssertionError),
                contextlib.redirect_stdout(StringIO()) as out,
            ):
                result = cli.main(["check-project-files"])
        self.assertEqual(result, 0)
        body = json.loads(out.getvalue())
        self.assertEqual(body["mcp_sha256"], expected)
        self.assertEqual(body["scope"], "project_files_only")
        self.assertEqual(body["issues"], {})

    def test_private_worker_and_omitted_mcp_fixture_are_reported_without_file_contents(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            worker = "scripts/aetheros_vector_worker.py"
            target = root / worker
            target.parent.mkdir()
            target.write_text("should-never-appear")
            target.chmod(0o600)
            (root / "scripts/aetheros_bge_worker.py").symlink_to(target)
            with patch.object(cli, "ROOT", root), contextlib.redirect_stdout(StringIO()) as out:
                result = cli.main(["check-project-files"])
            self.assertEqual(result, 1)
            self.assertNotIn("should-never-appear", out.getvalue())
            self.assertNotIn(tmp, out.getvalue())
            issues = json.loads(out.getvalue())["issues"]
            self.assertEqual(issues[worker], "container_read_permission")
            self.assertEqual(issues["scripts/aetheros_bge_worker.py"], "not_regular")
            self.assertEqual(issues["tests/test_retrieval_hermes.py"], "missing")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
