"""Synthetic local Git fixtures only. No upstream code, Docker, model or credentials."""

from dataclasses import replace
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from aetheros.history.repository import Defect, Repository, Revision
from aetheros.history.snapshot import digest


class RepositoryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "example.git"
        self.repo.mkdir()
        self.git("init", "-q", "--template=", "--object-format=sha1")
        paths = tuple(f"src/demo/{name}.py" for name in ("store", "format", "render"))
        self.profile = Repository("demo/example", "demo", "LICENSE", digest(b"sample"), paths)
        (self.repo / "LICENSE").write_bytes(b"sample")
        for path in (*paths, "tests/test_format.py"):
            self.write(path, b"def sample(): return 0\n")
        self.parent = self.commit()
        self.target = paths[1]
        self.write(self.target, b"def sample(): return 42\n")
        self.write("tests/test_format.py", b"assert False\n")
        self.fixed = self.commit()
        self.defect = Defect("A1", self.profile, 1, self.parent, self.fixed, (self.target,))

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
            cwd=self.repo, env=dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1",
                                    GIT_CONFIG_GLOBAL="/dev/null", GIT_ALLOW_PROTOCOL=""),
        ).decode().strip()

    def write(self, name, data):
        dest = self.repo / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "-qm", "local fixture")
        return Revision(self.git("rev-parse", "HEAD"), self.git("rev-parse", "HEAD^{tree}"))

    def test_model_cannot_read_dirty_fixed_or_judge_files(self):
        self.write(self.target, b"do not use")
        files = self.defect.model_files(self.root)
        self.assertEqual(set(files), set(self.profile.readable))
        self.assertEqual(files[self.target], b"def sample(): return 0\n")
        base, fixed, _ = self.defect.compare(self.root)
        self.assertEqual(base, files)
        self.assertEqual(fixed[self.target], b"def sample(): return 42\n")
        self.assertEqual((self.repo / self.target).read_bytes(), b"do not use")

    def test_wrong_tree_license_or_missing_objects(self):
        with self.assertRaises(ValueError):
            replace(self.defect, parent=replace(self.parent, tree="0"*40)).compare(self.root)
        with self.assertRaises(ValueError):
            replace(self.defect, repository=replace(self.profile, license_sha256="0"*64)).compare(self.root)
        with self.assertRaises(subprocess.CalledProcessError):
            replace(self.defect, parent=replace(self.parent, commit="0"*40)).compare(self.root)
        with self.assertRaises(FileNotFoundError):
            self.defect.compare(self.root / "absent")

    def test_extra_module_or_wrong_parent_blocks_comparison(self):
        self.write("src/demo/render.py", b"print(42)")
        later = self.commit()
        with self.assertRaisesRegex(ValueError, "first parent"):
            replace(self.defect, fixed=later).compare(self.root)
        with self.assertRaisesRegex(ValueError, "source changes"):
            replace(self.defect, parent=self.fixed, fixed=later).compare(self.root)

    def test_reject_nested_or_nonregular_python_sources(self):
        self.write("src/demo/hidden/tool.py", b"pass")
        later = self.commit()
        with self.assertRaises(ValueError):
            self.defect.at(self.root, later).sources()
        (self.repo / "src/demo/hidden/tool.py").unlink()
        (self.repo / "src/demo/link.py").symlink_to("format.py")
        with self.assertRaises(ValueError):
            self.defect.at(self.root, self.commit()).sources()

    def test_model_scope_rejects_judge_material_and_dot_segments(self):
        for path in ("../bad.py", "tests/test_demo.py", "src/demo/test_leak.py",
                     "src/demo/oracle.py", "src/demo/.env", "src/other/code.py"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                replace(self.profile, readable=self.profile.readable + (path,))
        with self.assertRaises(ValueError):
            replace(self.profile, readable=self.profile.readable[:2])

    def test_read_only_path_and_multi_file_policy(self):
        files = self.defect.model_files(self.root)
        with self.assertRaises(ValueError):
            self.defect.overlay(files, {"src/demo/store.py": b"change"})
        with self.assertRaises(ValueError):
            self.defect.overlay(files, {self.target: b""})
        dual = replace(self.defect, edits=self.profile.readable[:2])
        with self.assertRaisesRegex(ValueError, "multi-file"):
            dual.authorize(self.root, "fixture issue", {})
