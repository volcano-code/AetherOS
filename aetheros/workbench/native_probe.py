"""Source of the fixed test launcher, mounted into the disposable container only."""

import contextlib
import io
import json
import os
from pathlib import Path
import re
import sys
import unittest


class Capture:
    def __init__(self):
        self.items = []
        self.calls = []
        self.problem = ""
        self.missing = ""
        self.kind = ""
        self.skipped = 0
        self.deselected = 0

    def pytest_collection_finish(self, session):
        self.items = [it.nodeid for it in session.items]

    def pytest_deselected(self, items):
        self.deselected += len(items)

    def pytest_collectreport(self, report):
        if report.failed:
            self.problem = "collection_error"
            self.diagnose(str(report.longrepr))
        if report.skipped:
            self.skipped += 1

    def pytest_runtest_makereport(self, item, call):
        if call.excinfo is not None:
            error = call.excinfo.value
            kind = type(error).__name__
            if isinstance(error, ImportError) or kind == "FixtureLookupError":
                self.problem = "dependency_missing"
                name = getattr(error, "name", "") or getattr(error, "argname", "")
                self.missing = (
                    name
                    if isinstance(name, str) and re.fullmatch(r"[\w.]{1,100}", name, re.ASCII)
                    else ""
                )
            elif isinstance(error, FileNotFoundError):
                self.problem = "missing_data"
            if not self.kind:
                self.kind = kind[:80]

    def pytest_runtest_logreport(self, report):
        if report.skipped:
            self.skipped += 1
        elif report.when == "call":
            self.calls.append([report.nodeid, report.outcome])
        elif report.failed:
            self.problem = self.problem or "setup_error"

    def diagnose(self, text):
        match = re.search(r"No module named ['\"]([\w.]+)['\"]", text)
        if match:
            self.problem = "dependency_missing"
            self.missing = match[1][:100]
        elif "ModuleNotFoundError" in text or "ImportError:" in text:
            self.problem = "dependency_missing"
        elif "FileNotFoundError:" in text:
            self.problem = "missing_data"


class Native(unittest.TestCase):
    def test_project(self):
        root = Path("/workspace/project")
        suite = json.loads(Path("/workspace/selector.json").read_bytes())
        paths = [str(root / "src"), str(root), "/workspace/deps", "/opt/testdeps"]
        os.environ.update(
            PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONPATH=os.pathsep.join(paths),
            PATH=os.environ["PATH"] + ":/workspace/entrypoints",
        )
        sys.path.insert(0, "/opt/testdeps")
        import pytest

        os.chdir(root)
        sys.path[:0] = paths
        # Let the project's tests package own its imports, including conftest and helpers.
        for key in ("tests", "tests.test_native"):
            sys.modules.pop(key, None)
        capture = Capture()
        output = io.StringIO()
        args = [
            "-q",
            "--assert=plain",
            "-p",
            "no:cacheprovider",
            "-o",
            "addopts=",
            "--color=no",
            "--disable-warnings",
            "--rootdir=.",
            suite,
        ]
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = int(pytest.main(args, plugins=[capture]))
        if code not in (0, 1):
            capture.diagnose(output.getvalue())
        print(json.dumps(dict(pytest=pytest.__version__, exit=code, **vars(capture))))
