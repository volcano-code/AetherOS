"""Native comparisons bind both source revisions to one allowlisted test bundle."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from uuid import uuid4

from aetheros.workbench.local_repository import Repository, git


def commit(root, message):
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=local@example.invalid",
        "commit",
        "-qm",
        message,
    )
    return git(root, "rev-parse", "HEAD").decode().strip()


def checkout(root, files):
    root.mkdir()
    git(root, "init", "-q", "--template=")
    for path, text in files.items():
        f = root / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return commit(root, "parent")


MODULE = "tests/unit/test_count.py"
METHOD = MODULE + "::TestOrder::test_zero"
CONFIG = """[project.scripts]
stock = "item:main"
[tool.hatch.build.hooks.vcs]
version-file = "src/store/_version.py"
"""
FILES = {
    "src/item.py": "def count(x):\n    return x - 1\n",
    "src/store/__init__.py": "from ._version import __version__\n",
    MODULE: "class TestOrder:\n    def test_zero(self):\n        assert True\n",
    "tests/data/known.json": '{"value":0}\n',
    "tests/data/secret.txt": "private",
    "tests/data/.env": "private",
    "tests/private.txt": "private",
    "config.yml": "private",
    "pyproject.toml": CONFIG,
}


class NativeFiles(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "store"
        self.base = checkout(self.root, FILES)
        (self.root / "src/item.py").write_text("def count(x):\n    return x\n")
        (self.root / MODULE).write_text(
            "from item import count\nclass TestOrder:\n    def test_zero(self):\n        assert count(0) == 0\n"
        )
        (self.root / "tests/data/known.json").write_text('{"value":1}\n')
        (self.root / "tests/data/pointer.txt").symlink_to("known.json")
        self.fixed = commit(self.root, "fix")
        (self.root / "tests/data/known.json").write_text("uncommitted")
        (self.root / MODULE).write_text("uncommitted")
        self.specs = [str(self.root) + "::" + rev for rev in [self.base, self.fixed]]
        self.repos = [Repository.open(spec) for spec in self.specs]

    def registry(self, deps=()):
        from aetheros.workbench.native_snapshot import Registry

        return Registry(dict(zip([r.key for r in self.repos], self.specs)), self.repos, deps)

    def test_only_pinned_regular_fixture_files_and_explicit_build_metadata_reach_the_bundle(self):
        reg = self.registry()
        a, b = self.repos
        plan = reg.compare(a.key, b.key, METHOD)
        self.assertIn(MODULE, plan.common)
        self.assertIn(b"count(0)", plan.common[MODULE])
        self.assertEqual(plan.common["tests/data/known.json"], b'{"value":1}\n')
        self.assertNotIn("tests/data/pointer.txt", plan.common)
        self.assertNotIn(b"private", b"".join(plan.common.values()))
        self.assertIn("src/store/_version.py", plan.common)
        self.assertEqual(plan.entries, {"stock": "item:main"})
        self.assertEqual(plan.parent["src/item.py"], a.files["src/item.py"])
        self.assertEqual(plan.reference["src/item.py"], b.files["src/item.py"])
        self.assertFalse(plan.parent.keys() & plan.common.keys())
        self.assertNotIn(str(self.root), json.dumps(reg.describe()))
        self.assertIn(METHOD, reg.selectors(b.key))
        self.assertIn(MODULE, reg.selectors(a.key))
        self.assertNotIn(METHOD, a.tests)

    def test_wrong_lineage_unlisted_method_and_path_tricks_never_reach_runner(self):
        reg = self.registry()
        a, b = self.repos
        for selector in (
            "--collect-only",
            "tests/../../runner.py",
            METHOD + "[a]",
            MODULE + "::TestOrder::test_else",
        ):
            with self.assertRaises(ValueError):
                reg.compare(a.key, b.key, selector)
        with self.assertRaises(ValueError):
            reg.compare(b.key, a.key, METHOD)
        other = self.root.parent / "other"
        checkout(other, FILES)
        with self.assertRaises(ValueError):
            self.registry([str(other)])
        pin = git(other, "rev-parse", "HEAD").decode().strip()
        with self.assertRaises(ValueError):
            self.registry([str(other) + "::" + pin]).compare(a.key, b.key, METHOD)

    def test_operator_pinned_src_dependency_is_bound_and_cannot_shadow_project(self):
        a, b = self.repos
        dep = self.root.parent / "dep"
        pin = checkout(
            dep,
            {
                "src/assist/__init__.py": "def hello():\n    return 1\n",
                "tests/test_leak.py": "raise AssertionError\n",
            },
        )
        reg = self.registry([str(dep) + "::" + pin])
        plan = reg.compare(a.key, b.key, METHOD)
        self.assertIn("assist/__init__.py", plan.deps)
        self.assertEqual(len(plan.deps), 1)
        self.assertNotEqual(plan.binding, self.registry().compare(a.key, b.key, METHOD).binding)
        self.assertNotEqual(plan.binding, reg.compare(a.key, b.key, MODULE).binding)

    def test_changed_configuration_and_unsafe_version_hook_block_native_pair(self):
        for config in (
            "[tool.pytest]\ntestpaths=['tests']",
            CONFIG.replace("src/store", "../parent"),
        ):
            (self.root / "pyproject.toml").write_text(config)
            new = commit(self.root, "config")
            self.specs.append(str(self.root) + "::" + new)
            self.repos.append(Repository.open(self.specs[-1]))
            with self.assertRaises(ValueError):
                self.registry().compare(self.repos[-2].key, self.repos[-1].key, MODULE)

    def test_zero_test_inventory_cannot_authorize_a_compare(self):
        folder = self.root.parent / "empty"
        checkout(folder, {"foo.py": "def size():\n    return 0\n"})
        self.specs = [str(folder)]
        self.repos = [Repository.open(folder)]
        reg = self.registry()
        self.assertEqual(reg.selectors(self.repos[0].key), [])
        with self.assertRaises(ValueError):
            reg.compare(self.repos[0].key, self.repos[0].key, "tests")


def stats(failed=0, **kw):
    receipt = dict(
        status="completed",
        run=str(uuid4()),
        suite="a" * 64,
        total=2,
        failed=failed,
        skipped=0,
        environment="e" * 64,
        source="4" * 64,
        pytest="9.2.0",
    )
    receipt.update(kw)
    return receipt


class NativeJudgement(unittest.TestCase):
    def test_only_comparable_nonempty_clean_executions_can_establish_reproduction(self):
        from aetheros.workbench.native_tests import verdict

        before = stats(1)
        self.assertEqual(verdict(before, stats()), "reproduced")
        self.assertEqual(verdict(stats(), stats()), "unreproduced")
        self.assertEqual(verdict(before, stats(1)), "reference_failed")
        for difference in (
            dict(total=0),
            dict(run=before["run"]),
            dict(suite="1" * 64),
            dict(environment="0" * 64),
            dict(skipped=1),
            dict(pytest="7.0"),
        ):
            self.assertEqual(verdict(before, stats(**difference)), "inconclusive")
        self.assertEqual(verdict(stats(1, skipped=1), stats(skipped=1)), "inconclusive")
        for reason in (
            "dependency_missing",
            "timed_out",
            "unconfirmed",
            "collection_error",
            "no_tests",
        ):
            self.assertEqual(verdict(before, stats(status=reason)), reason)

    def test_timeout_and_unknown_termination_are_distinct_from_executed_tests(self):
        from aetheros.workbench.native_tests import classify

        record = SimpleNamespace(
            status="timed_out", termination_confirmed=True, cleanup_confirmed=True
        )
        self.assertEqual(classify(record)["status"], "timed_out")
        record.cleanup_confirmed = False
        self.assertEqual(classify(record)["status"], "unconfirmed")
        record.cleanup_confirmed = True
        record.status = "passed"
        record.stdout = "{}"
        self.assertEqual(classify(record)["status"], "invalid_receipt")

    def test_untrusted_summary_cannot_claim_success_with_partial_or_duplicate_nodes(self):
        from aetheros.workbench.native_tests import classify

        row = dict(
            pytest="9.2.0",
            exit=0,
            items=["a", "b"],
            calls=[["a", "passed"], ["b", "passed"]],
            problem="",
            kind="",
            missing="",
            skipped=0,
            deselected=0,
        )

        def check(**kw):
            raw = SimpleNamespace(
                status="passed",
                termination_confirmed=True,
                cleanup_confirmed=True,
                stdout=json.dumps(dict(row, **kw)),
            )
            return classify(raw)["status"]

        self.assertEqual(check(), "completed")
        for change in (
            dict(calls=[["a", "passed"]]),
            dict(items=["a", "a"]),
            dict(exit=True),
            dict(exit=1),
            dict(deselected=1),
            dict(calls=[["a", "passed"], ["a", "passed"]]),
        ):
            self.assertNotEqual(check(**change), "completed")
