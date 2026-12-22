"""No upstream import on the host. Fixed pytest selectors and independent behavioral probes."""

from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from aetheros.testing.snapshot import SnapshotStore
from aetheros.workspaces.files import WorkspaceSpec
from .admit_catalog import CLICK, CLICK_BASE, CONTRACTS, DOTENV, HUMANIZE
from .repository import GitSource
from .snapshot import digest

# Runs under the same fixed unittest, read-only workspace and no-network Docker backend as R3.
HARNESS = r'''
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import sys
import unittest


class Results:
    def __init__(self):
        self.calls = []
        self.errors = []

    def pytest_runtest_logreport(self, report):
        if report.when == "call":
            self.calls.append([report.nodeid, report.outcome])
        elif report.outcome != "passed":
            self.errors.append(report.when)


class Admission(unittest.TestCase):
    def test_case(self):
        base = Path.cwd()
        paths = [str(base / "src"), "/opt/testdeps"]
        sys.path[:0] = paths
        os.environ["PYTHONPATH"] = os.pathsep.join(paths)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        if SELECTORS:
            import pytest
            import tests
            os.chdir(base / "native")
            tests.__path__ = [str(Path.cwd() / "tests")]
            results = Results()
            args = ["-q", "--assert=plain", "-p", "no:cacheprovider", *SELECTORS]
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = pytest.main(args, plugins=[results])
            data = dict(pytest=pytest.__version__, exit=int(code),
                        calls=results.calls, errors=results.errors)
        else:
            data = runpy.run_path("independent.py")["observations"]
        print(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
'''


def hashes(files):
    return {p: digest(b) for p, b in sorted(files.items())}


def fingerprint(value):
    return digest(canonical_json(value).encode())


def envelope(selectors):
    return {
        "tests/__init__.py": b"",
        "tests/test_harness.py": ("SELECTORS = " + repr(list(selectors)) + "\n" + HARNESS).encode(),
    }


def suites(case, fixed_tree):
    contract = CONTRACTS[case.repository]
    selectors = contract.NATIVE[case.key]
    paths = {selector.split("::")[0].replace("upstream/", "tests/") for selector in selectors}
    if case.repository == CLICK:
        paths.add("tests/conftest.py")
    if case.repository == DOTENV:
        paths.update(("tests/conftest.py", "tests/test_lib.py", "tests/__init__.py"))
    native = envelope(selectors)
    for path, raw in fixed_tree.read(sorted(paths)).items():
        location = path.replace("tests/", "upstream/") if case.repository == CLICK else path
        native["native/" + location] = raw
    independent = {**envelope(()), "independent.py": contract.DRIVER[case.key].encode()}
    return {"native": native, "independent": independent}


def dependencies(case, root):
    if case.repository == DOTENV:
        return GitSource(CLICK.directory(root), CLICK_BASE, CLICK).sources()
    if case.repository == HUMANIZE:
        return {"src/humanize/_version.py": b'__version__ = "0+offline"\n'}
    return {}


def prepare(case, root, image):
    parent, fixed, upstream = case.compare(root)
    contract = CONTRACTS[case.repository]
    wrong = case.overlay(fixed, contract.wrong(case.key, fixed))
    if wrong == fixed or wrong == parent:
        raise ValueError("invalid negative control")
    variants = {"parent": parent, "fixed": fixed, "wrong": wrong}
    if len(case.edits) > 1:
        for path in case.edits:
            variants["only_" + Path(path).stem] = case.overlay(parent, {path: fixed[path]})
    support, tests = dependencies(case, root), suites(case, upstream)
    if parent.keys() & support.keys():
        raise ValueError("dependency shadows source")
    issue = contract.ISSUE[case.key]
    spec = dict(
        case=asdict(case), issue=issue, issue_sha256=digest(issue.encode()),
        image=image, backend_digest=DockerTestBackend(image).digest,
        source_sha256={key: fingerprint(hashes(files)) for key, files in variants.items()},
        dependencies_sha256=fingerprint(hashes(support)),
        selectors=list(contract.NATIVE[case.key]), negative_control=contract.NOTE[case.key],
        native_sha256=fingerprint(hashes(tests["native"])),
        independent_sha256=fingerprint([hashes(tests["independent"]), contract.EXPECTED[case.key]]),
    )
    return spec, variants, support, tests


def execute(image, files, target):
    run = str(uuid4())
    backend = DockerTestBackend(image)
    with TemporaryDirectory(prefix="r404-") as tmp:
        folder = Path(tmp)
        root = folder / "input"
        for name, raw in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        spec = WorkspaceSpec(root, (target,), "oss-admission",
                             read_only_paths=tuple(k for k in files if k != target))
        store = SnapshotStore(folder / "snapshots")
        snapshot = store.capture(spec, run_id=run, expected_revision=store.revision_for(spec))
        store.validate(snapshot)
        result = backend.run(run_id=run, snapshot_root=snapshot.root)
        store.validate(snapshot)
        if (result.status != "passed" or result.exit_code != 0 or result.oom_killed
                or not result.cleanup_confirmed or not result.termination_confirmed
                or result.run_id != run or result.image_id != image
                or result.backend_digest != backend.digest):
            raise ValueError("unconfirmed isolated execution: " + result.reason_code)
        data = parse_protocol_json(result.stdout.encode())
        if result.stdout != canonical_json(data) + "\n":
            raise ValueError("unexpected driver output")
        return data, dict(run_id=run, revision=snapshot.revision, duration_ms=result.duration_ms)


def grade_native(data, selectors):
    if (type(data) is not dict or data.keys() != {"pytest", "exit", "calls", "errors"}
            or data["pytest"] != "9.2.0" or data["errors"] != []
            or type(data["calls"]) is not list or not data["calls"]):
        raise ValueError("pytest did not run the selected tests")
    calls = data["calls"]
    if not all(type(row) is list and len(row) == 2 and type(row[0]) is str
               and row[1] in ("passed", "failed") for row in calls):
        raise ValueError("skipped or malformed tests")
    names = sorted(name for name, _ in calls)
    failed = sorted(name for name, outcome in calls if outcome == "failed")
    if (len(set(names)) != len(names)
            or {name.split("[", 1)[0] for name in names} != set(selectors)
            or type(data["exit"]) is not int or data["exit"] != int(bool(failed))):
        raise ValueError("unstable pytest collection")
    return dict(total=len(names), matched=len(names)-len(failed),
                collection_sha256=fingerprint(names), observed_sha256=fingerprint(sorted(calls)))


def grade_independent(data, expected):
    if type(data) is not list or not expected or len(data) != len(expected):
        raise ValueError("incomplete independent observation")
    matched = sum(canonical_json(v) == canonical_json(e) for v, e in zip(data, expected, strict=True))
    return dict(total=len(expected), matched=matched, observed_sha256=fingerprint(data))


def exercise(case, prepared, variant, suite):
    spec, variants, support, tests = prepared
    source = variants[variant]
    files = {**source, **support, **tests[suite]}
    data, receipt = execute(spec["image"], files, case.edits[0])
    if suite == "native":
        grade = grade_native(data, spec["selectors"])
    else:
        grade = grade_independent(data, CONTRACTS[case.repository].EXPECTED[case.key])
    return dict(receipt, variant=variant, suite=suite, **grade)
