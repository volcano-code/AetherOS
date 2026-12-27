"""Run only the selected native suite inside the existing fixed Docker backend."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from aetheros.history.admission import require
from aetheros.history.admit_catalog import PYTEST_IMAGE
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger import canonical_json
from aetheros.testing.backend import BackendUnavailable, DockerTestBackend, TestLimits

from .native_snapshot import ENTRY

LIMITS = TestLimits(output_bytes=512 * 1024)
HARNESS = Path(__file__).with_name("native_probe.py").read_bytes()
SCRIPT = """#!/usr/local/bin/python -IB
import sys
sys.path[:0] = ['/workspace/project/src', '/workspace/project', '/workspace/deps', '/opt/testdeps']
from {module} import {function} as main
sys.exit(main())
"""
FIELDS = {"pytest", "exit", "items", "calls", "kind", "problem", "missing", "skipped", "deselected"}
PROBLEMS = {"collection_error", "dependency_missing", "missing_data", "setup_error"}


def environment(plan):
    return environment_id(plan.description)


def environment_id(description):
    return fingerprint(
        dict(
            image=PYTEST_IMAGE,
            backend=DockerTestBackend(PYTEST_IMAGE, limits=LIMITS).digest,
            harness=digest(HARNESS),
            wrapper=digest(SCRIPT.encode()),
            suite=description["suite"],
            tests=description["tests"],
            dependencies=description["dependency_digest"],
            pins=description["dependencies"],
            entries=description["entries"],
        )
    )


def _summary(row):
    require(
        type(row) is dict
        and set(row) == FIELDS
        and all(
            type(row[k]) is int and 0 <= row[k] <= 10000 for k in ("exit", "skipped", "deselected")
        )
        and type(row["pytest"]) is str
        and re.fullmatch(r"\d+\.\d+\.\d+", row["pytest"])
        and type(row["problem"]) is str
        and row["problem"] in PROBLEMS | {""}
        and all(
            type(row[k]) is str and re.fullmatch(r"[\w.]{0,100}", row[k], re.ASCII)
            for k in ("kind", "missing")
        ),
        "malformed native receipt",
    )
    if row["problem"]:
        return dict(status=row["problem"], missing=row["missing"], kind=row["kind"])
    if row["exit"] == 5 or (not row["items"] and row["exit"] == 0):
        return dict(status="no_tests")
    if row["exit"] not in (0, 1):
        return dict(status="collection_error")
    if row["skipped"] or row["deselected"]:
        return dict(status="inconclusive", skipped=row["skipped"], deselected=row["deselected"])
    items, calls = row["items"], row["calls"]
    require(
        type(items) is list
        and items
        and type(calls) is list
        and all(type(n) is str and 0 < len(n) <= 2048 for n in items)
        and len(items) == len(set(items))
        and all(
            type(c) is list and len(c) == 2 and type(c[0]) is str and c[1] in ("passed", "failed")
            for c in calls
        )
        and sorted(items) == sorted(c[0] for c in calls),
        "incomplete test collection",
    )
    errors = sorted(name for name, result in calls if result == "failed")
    require(bool(errors) == bool(row["exit"]), "exit code and outcomes differ")
    # Never export parameter values, assertion text, stdout, paths from tracebacks, or locals.
    failures = sorted(
        {
            f.split("[", 1)[0]
            for f in errors
            if re.fullmatch(r"tests/[\w/]+\.py(?:::\w+){1,2}", f.split("[", 1)[0], re.ASCII)
        }
    )
    return dict(
        status="completed",
        suite=fingerprint(sorted(items)),
        outcomes=fingerprint(sorted(calls)),
        total=len(items),
        failed=len(errors),
        skipped=0,
        failures=failures[:12],
        kind=row["kind"],
        pytest=row["pytest"],
    )


def classify(result):
    if not (result.termination_confirmed and result.cleanup_confirmed):
        return dict(status="unconfirmed")
    if result.status in ("timed_out", "output_limit"):
        return dict(status=result.status)
    if result.status != "passed":
        return dict(status="runner_failed")
    try:
        return _summary(parse_protocol_json(result.stdout.encode()))
    except (TypeError, ValueError, KeyError, OverflowError, RecursionError):
        return dict(status="invalid_receipt")


def verdict(before, after):
    for side in (before, after):
        if side["status"] != "completed":
            return side["status"]
    if (
        before["run"] == after["run"]
        or not before["total"]
        or before["skipped"]
        or after["skipped"]
        or any(before[k] != after[k] for k in ("environment", "pytest", "suite", "total"))
    ):
        return "inconclusive"
    if after["failed"]:
        return "reference_failed"
    return "reproduced" if before["failed"] else "unreproduced"


def stage(plan, sources, root):
    require(
        not sources.keys() & plan.common.keys()
        and plan.description["tests"] == fingerprint(hashes(plan.common))
        and plan.description["dependency_digest"] == fingerprint(hashes(plan.deps)),
        "native bundle changed",
    )
    files = {
        "tests/__init__.py": b"",
        "tests/test_native.py": HARNESS,
        "selector.json": canonical_json(plan.description["suite"]).encode(),
    }
    files.update({"project/" + key: raw for key, raw in (sources | plan.common).items()})
    files.update({"deps/" + key: raw for key, raw in plan.deps.items()})
    for name, target in plan.entries.items():
        require(
            re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name) and ENTRY.fullmatch(target),
            "invalid console metadata",
        )
        module, function = target.split(":")
        files["entrypoints/" + name] = SCRIPT.format(module=module, function=function).encode()
    root.mkdir(mode=0o755)
    for key, content in files.items():
        path = root / key
        require(
            not Path(key).is_absolute() and ".." not in Path(key).parts, "invalid snapshot path"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(content)
        path.chmod(0o555 if key.startswith("entrypoints/") else 0o444)
    for folder in [root, *root.rglob("*")]:
        if folder.is_dir():
            folder.chmod(0o755)


def run(plan, sources):
    backend = DockerTestBackend(PYTEST_IMAGE, limits=LIMITS)
    with TemporaryDirectory(prefix="native-test-") as tmp:
        root = Path(tmp) / "input"
        stage(plan, sources, root)
        run_id = str(uuid4())
        try:
            result = backend.run(run_id=run_id, snapshot_root=root)
        except BackendUnavailable:
            return dict(status="environment_missing", image=PYTEST_IMAGE)
    require(
        result.run_id == run_id
        and result.backend_digest == backend.digest
        and result.image_id == PYTEST_IMAGE,
        "wrong test backend",
    )
    return dict(
        classify(result),
        run=run_id,
        source=fingerprint(hashes(sources)),
        image=PYTEST_IMAGE,
        environment=environment(plan),
        backend=backend.digest,
        duration_ms=result.duration_ms,
        cleaned=result.cleanup_confirmed,
        exited=result.termination_confirmed,
    )
