"""Exercise JSON calls on an imported package, with no task-specific adapter."""

import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import native_partition as run, native_snapshot  # noqa: E402
from aetheros.workbench.local_repository import Repository  # noqa: E402

SUITE = "tests/test_r53_contract.py"
TESTS = """
from importlib import import_module
import json
from pathlib import Path
import pytest

path, module, name, cases, answers = json.loads(PAYLOAD)
package = import_module(module)
assert Path(package.__file__).resolve() == Path(__file__).resolve().parents[1]/path
entry = getattr(package, name)


@pytest.mark.parametrize("index", range(len(cases)))
def test_direct(index):
    try:
        value = ["value", entry(*cases[index])]
    except Exception as exc:
        value = ["error", type(exc).__name__]
    assert json.dumps(value, sort_keys=True, allow_nan=False) == json.dumps(answers[index], sort_keys=True, allow_nan=False)
"""


def harness(task, control):
    path, name = task["path"], task["symbol"]
    require(
        re.fullmatch(r"(?:src/)?(?:[A-Za-z_]\w*/)+[A-Za-z_]\w*\.py", path, re.ASCII)
        and task["qualified"] == name
        and name.isidentifier()
        and control["driver"] == "return ENTRY(*x)",
        "expected direct calls",
    )
    module = (
        path.removeprefix("src/").removesuffix(".py").replace("/", ".").removesuffix(".__init__")
    )
    payload = json.dumps([path, module, name, control["rows"], control["after"]], allow_nan=False)
    return TESTS.replace("PAYLOAD", repr(payload)).encode()


# Frozen local copy of the dependency removed from Python 3.12's standard library.
DISTUTILS = "10edd5b1b68d45d6320599934cbc076eb27363bed2a542bb64fb698442f27b32"
DISTRIBUTION = "setuptools==68.1.2/_distutils"


def dependencies(source):
    if not re.search(rb"^import distutils(?:\.|\s|$)", source, re.M):
        return {}
    from os import environ

    folder = Path(
        environ.get("AETHEROS_DISTUTILS", "/usr/lib/python3/dist-packages/setuptools/_distutils")
    )
    modules = {
        "distutils/" + p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*.py")
        if not p.is_symlink()
    }
    require(fingerprint(hashes(modules)) == DISTUTILS, "pinned offline distutils required")
    return modules


def package(root, task, control):
    def files(revision):
        repo = Repository.open(str(root) + "::" + task[revision])
        path = task["path"]
        prefix = "src/" if path.startswith("src/") else ""
        prefix += path.removeprefix("src/").split("/")[0] + "/"
        require(path in repo.files, "missing package")
        return {p: b for p, b in repo.files.items() if p.startswith(prefix) and "/tests/" not in p}

    parent, reference = files("parent"), files("fixed")
    tests = {SUITE: harness(task, control)}
    deps = dependencies(parent[task["path"]])
    desc = dict(
        parent_revision=task["parent"],
        revision=task["fixed"],
        original=fingerprint(hashes(parent)),
        comparison=fingerprint(hashes(reference)),
        entries={},
        dependencies=[DISTRIBUTION] if deps else [],
        dependency_digest=fingerprint(hashes(deps)),
        suite=SUITE,
        tests=fingerprint(hashes(tests)),
    )
    return native_snapshot.Plan(parent, reference, tests, deps, {}, desc)


def execute(root, task, control, deltas=None):
    plan = package(root, task, control)
    versions = dict(parent=plan.parent, reference=plan.reference)
    for label, delta in (deltas or {}).items():
        require(label not in versions and list(delta) == [task["path"]], "invalid package edit")
        versions[label] = plan.parent | delta
    return dict(
        plan=plan.description,
        sources={k: fingerprint(hashes(v)) for k, v in versions.items()},
        runs={k: run.run(plan, v, None) for k, v in versions.items()},
    )


def verify(task, control, bundle, arms=()):
    desc = bundle["plan"]
    same([desc["parent_revision"], desc["revision"]], [task["parent"], task["fixed"]])
    same(desc["suite"], SUITE)
    same(desc["entries"], {})
    same(desc["dependencies"], [DISTRIBUTION] if desc["dependencies"] else [])
    same(desc["dependency_digest"], DISTUTILS if desc["dependencies"] else fingerprint({}))
    same(desc["tests"], fingerprint({SUITE: digest(harness(task, control))}))
    names = ["parent", "reference", *arms]
    same(list(bundle["runs"]), names)
    same(list(bundle["sources"]), names)
    plan = SimpleNamespace(description=desc, binding=fingerprint(desc))
    ids = set()
    results = {}
    for name, row in bundle["runs"].items():
        source = bundle["sources"][name]
        if name in ("parent", "reference"):
            same(source, desc["original" if name == "parent" else "comparison"])
        same(row["collection"], bundle["runs"]["parent"]["collection"])
        run.verify_receipt(plan, source, None, row)
        require(row["run"] not in ids, "reused package execution")
        ids.add(row["run"])
        same([n["name"] for n in row["nodes"]], [SUITE + "::test_direct"] * len(control["rows"]))
        results[name] = row["failed_indices"]
    failed = [
        i
        for i, (a, b) in enumerate(zip(control["before"], control["after"], strict=True))
        if fingerprint(a) != fingerprint(b)
    ]
    same(results["parent"], failed)
    same(results["reference"], [])
    return results
