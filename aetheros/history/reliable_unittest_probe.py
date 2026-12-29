"""Extra launcher for the recorded unittest case, inside the isolated runner only."""

import contextlib
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import unittest


class Report(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.parts = []

    def addSubTest(self, test, subtest, err):
        params = json.dumps(
            dict(subtest.params), allow_nan=False, sort_keys=True, separators=(",", ":")
        )
        outcome = err[0].__name__ if err else ""
        self.parts.append([sha256(params.encode()).hexdigest(), outcome])
        super().addSubTest(test, subtest, err)


class Direct(unittest.TestCase):
    def test_project(self):
        root = Path("/workspace/project")
        target = json.loads(Path("/workspace/selector.json").read_bytes())
        file, owner, method = target.split("::")
        sys.path[:0] = [str(root / "src"), str(root), "/workspace/deps", "/opt/testdeps"]
        os.chdir(root)
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture), contextlib.redirect_stderr(capture):
            spec = importlib.util.spec_from_file_location("upstream_test", root / file)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            case = getattr(module, owner)
            self.assertTrue(issubclass(case, unittest.TestCase))
            result = Report()
            unittest.TestSuite([case(method)]).run(result)
        print(
            json.dumps(
                dict(
                    ran=result.testsRun,
                    skipped=len(result.skipped)
                    + len(result.expectedFailures)
                    + len(result.unexpectedSuccesses),
                    failed=len(result.errors) + len(result.failures),
                    parts=result.parts,
                    ok=result.wasSuccessful(),
                )
            )
        )
