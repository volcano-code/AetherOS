"""Optional pinned pure-Python distributions and translations for isolated tests only."""

from base64 import urlsafe_b64encode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_21_native import FILES, checkout, commit
from aetheros.workbench import native_probe, native_snapshot, native_tests
from aetheros.workbench.local_repository import Repository


def record(path, data, name="addon/tool.py"):
    dist = path / "addon-1.0.dist-info"
    dist.mkdir()
    p = path / name
    p.parent.mkdir(exist_ok=True)
    p.write_bytes(data)
    digest = urlsafe_b64encode(sha256(data).digest()).decode().rstrip("=")
    (dist / "RECORD").write_text(
        f"{name},sha256={digest},{len(data)}\naddon/pass.env,,\naddon-1.0.dist-info/RECORD,,\n"
    )
    return dist / "RECORD"


class Dependencies(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.data = b"raise RuntimeError('must never run on the host')\n"
        self.record = record(self.root, self.data)
        self.out = self.root / "offline.json"
        self.repo = self.root / "store"
        self.po = "src/store/locale/en/LC_MESSAGES/store.po"
        self.base = checkout(self.repo, {**FILES, self.po: "messages"})
        self.spec = str(self.repo) + "::" + self.base

    def registry(self, *dependencies, spec=None):
        repo = Repository.open(spec or self.spec)
        reg = native_snapshot.Registry({repo.key: spec or self.spec}, [repo], dependencies)
        return reg.compare(repo.key, repo.key, "tests")

    def build(self, **kw):
        from aetheros.workbench.native_bundle import build

        sha = build([self.record], self.out, **kw)
        self.assertEqual(sha, sha256(self.out.read_bytes()).hexdigest())
        self.assertFalse(self.out.stat().st_mode & 0o077)
        return str(self.out) + "::sha256:" + sha

    def test_only_recorded_python_sources_enter_an_immutable_private_test_bundle(self):
        spec = self.build()
        plan = self.registry(spec)
        self.assertEqual(plan.deps, {"addon/tool.py": self.data})
        self.assertFalse(any(p.startswith("addon") for p in plan.parent))
        self.assertEqual(plan.description["dependencies"][0]["packages"], ["addon"])
        self.assertNotIn(str(self.root), str(plan.description))
        self.assertNotEqual(
            native_tests.environment(plan), native_tests.environment(self.registry())
        )
        with self.assertRaises(ValueError):
            self.registry(spec, spec)
        with self.assertRaises(FileExistsError):
            self.build()
        self.out.write_bytes(self.out.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            self.registry(spec)

    def test_reject_changed_raw_files_symlinks_and_paths_outside_record_root(self):
        raw = self.root / "addon/tool.py"
        raw.write_bytes(self.data.replace(b"host", b"site"))
        with self.assertRaises(ValueError):
            self.build()
        raw.unlink()
        (self.root / "other.py").write_bytes(self.data)
        raw.symlink_to("../other.py")
        with self.assertRaises(ValueError):
            self.build()
        self.record.write_text("../other.py,sha256=,1\n")
        with self.assertRaises(ValueError):
            self.build()
        self.assertFalse(self.out.exists())

    def test_catalog_must_come_from_the_configured_git_blob(self):
        from aetheros.workbench import native_bundle

        payload = b"\xde\x12\x04\x95" + b"\0" * 28
        with patch.object(native_bundle, "compile_po", return_value=payload) as compiler:
            spec = self.build(source=self.spec, msgfmt=self.record)
        compiler.assert_called_once_with(self.record, b"messages")
        plan = self.registry(spec)
        self.assertEqual(plan.common[self.po[:-2] + "mo"], payload)
        self.assertEqual(plan.description["catalogs"], 1)
        (self.repo / self.po).write_text("changed")
        other = str(self.repo) + "::" + commit(self.repo, "other")
        with self.assertRaises(ValueError):
            self.registry(spec, spec=other)

    def test_fixture_name_is_available_but_exception_details_are_private(self):
        class FixtureLookupError(Exception):
            argname = "benchmark"

        capture = native_probe.Capture()
        capture.pytest_runtest_makereport(
            None, SimpleNamespace(excinfo=SimpleNamespace(value=FixtureLookupError("private")))
        )
        self.assertEqual(capture.problem, "dependency_missing")
        self.assertEqual(capture.missing, "benchmark")
        self.assertNotIn("private", str(vars(capture)))

    def test_large_node_inventory_has_a_bounded_larger_test_output_budget(self):
        limits = native_tests.LIMITS
        self.assertEqual(limits.output_bytes, 512 * 1024)
        self.assertEqual(limits.timeout_seconds, 30)
