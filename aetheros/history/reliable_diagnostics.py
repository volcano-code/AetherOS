"""Post-hoc probes for the three inconclusive upstream receipts. Never used for grading."""

import ast
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from aetheros.workbench import native_snapshot, native_tests as runner
from aetheros.workbench.local_repository import Repository
from . import reliable_confirmation as trial, reliable_native as native
from .admission import require
from .admit_runner import fingerprint, hashes
from .fourteen_score import same
from .reliable_study import EV, digest, read

OUTPUT = EV / "diagnostics.json"
PROBE = Path(__file__).with_name("reliable_unittest_probe.py").read_bytes()
TAGS = "tests/test_tags.py::"
EMPTY = tuple(
    TAGS + name + "::test_empty_platforms"
    for name in ("TestCPythonTags", "TestGenericTags", "TestCompatibleTags")
)
WARN = TAGS + "TestSysTags::test_warn_forwarded_to_generic_tags"
SUBTEST = "tests/test_more.py::DistinctPermutationsTests::test_r"
CASES = {
    "blind-F05": (EMPTY, ("baseline", "reliable")),
    "extension-F05": ((WARN,), ("reliable",)),
    "extension-F16": ((SUBTEST,), ("scoped",)),
}
IMPORTS = (
    "from __future__ import annotations",
    "import collections.abc",
    "import pytest",
    "from packaging import tags",
)


def extract(raw, target):
    """Retain the selected upstream method and its fixtures at the original line offsets."""
    require(target in (*EMPTY, WARN), "unregistered test")
    _, owner, method = target.split("::")
    tree = ast.parse(raw)
    imports = [
        x
        for x in tree.body
        if isinstance(x, (ast.Import, ast.ImportFrom)) and ast.unparse(x) in IMPORTS
    ]
    same([ast.unparse(x) for x in imports], IMPORTS)
    (cls,) = [x for x in tree.body if isinstance(x, ast.ClassDef) and x.name == owner]
    hooks, fixtures, marks = [], [], []
    if target == WARN:
        (fixture,) = [
            x
            for x in tree.body
            if isinstance(x, ast.FunctionDef) and x.name == "_disable_musl_detection"
        ]
        fixtures = [fixture]
        hooks = ["teardown_method"]
        marks = ["pytest.mark.usefixtures('_disable_musl_detection')"]
    require(not cls.bases and not cls.keywords, "unsupported class")
    same([ast.unparse(x) for x in cls.decorator_list], marks)
    require(all(isinstance(x, ast.FunctionDef) for x in cls.body), "unsupported test class")
    same([x.name for x in cls.body if not x.name.startswith("test_")], hooks)
    keep = [x for x in cls.body if x.name in [*hooks, method]]
    same([x.name for x in keep], [*hooks, method])

    raw_lines = raw.splitlines(keepends=True)
    selected = [b"\n"] * len(raw_lines)
    for node in [*imports, *fixtures, cls, *keep]:
        start = min([node.lineno] + [x.lineno for x in getattr(node, "decorator_list", ())]) - 1
        end = node.lineno if node is cls else node.end_lineno
        selected[start:end] = raw_lines[start:end]
    fragment = b"".join(selected)
    actual = ast.parse(fragment)
    cls.body = keep
    cls.end_lineno, cls.end_col_offset = keep[-1].end_lineno, keep[-1].end_col_offset
    tree.body = [*imports, *fixtures, cls]
    require(
        ast.dump(tree, include_attributes=True) == ast.dump(actual, include_attributes=True)
        and not any(isinstance(x, ast.Name) and x.id == "pretend" for x in ast.walk(actual)),
        "selected test changed or uses missing dependency",
    )
    return fragment


def validate_parts(record):
    require(
        type(record) is dict
        and set(record) == {"ran", "skipped", "failed", "ok", "parts"}
        and all(type(record[k]) is int for k in ("ran", "skipped", "failed"))
        and record["ran"] == 1
        and record["skipped"] == 0
        and type(record["parts"]) is list
        and len(record["parts"]) == 16,
        "incomplete method",
    )
    ids = []
    failed = 0
    for pair in record["parts"]:
        require(
            type(pair) is list
            and len(pair) == 2
            and all(type(x) is str for x in pair)
            and re.fullmatch("[a-f0-9]{64}", pair[0])
            and re.fullmatch("[A-Za-z0-9_]{0,80}", pair[1]),
            "bad subtest",
        )
        ids.append(pair[0])
        failed += bool(pair[1])
    require(
        len(set(ids)) == 16 and failed == record["failed"] and record["ok"] is (failed == 0),
        "subtest discrepancy",
    )
    return ids


def _unittest(plan, source):
    backend = runner.DockerTestBackend(runner.PYTEST_IMAGE, limits=runner.LIMITS)
    run_id = str(uuid4())
    with TemporaryDirectory(prefix="diagnose-") as tmp:
        root = Path(tmp) / "input"
        runner.stage(plan, source, root)
        # Replace only the outer launcher in the scratch directory, never the upstream test.
        launcher = root / "tests/test_native.py"
        launcher.rename(root / "tests/original_probe.py")
        launcher.write_bytes(PROBE)
        launcher.chmod(0o444)
        result = backend.run(run_id=run_id, snapshot_root=root)
    require(
        result.termination_confirmed
        and result.cleanup_confirmed
        and result.status == "passed"
        and result.run_id == run_id
        and result.backend_digest == backend.digest
        and result.image_id == runner.PYTEST_IMAGE,
        "unconfirmed unittest execution",
    )
    parts = runner.parse_protocol_json(result.stdout.encode())
    validate_parts(parts)
    return dict(
        source=fingerprint(hashes(source)),
        backend=backend.digest,
        image=result.image_id,
        environment=runner.environment(plan),
        probe=digest(PROBE),
        result=parts,
    )


def _versions(root, task, entry):
    specs = [str(root) + "::" + task[key] for key in ("parent", "fixed")]
    parent, ref = map(Repository.open, specs)
    registry = native_snapshot.Registry({parent.key: specs[0], ref.key: specs[1]}, [parent, ref])
    for target in native.changed(parent.files, ref.files):
        file = target.partition("::")[0]
        plan = registry.compare(parent.key, ref.key, file)
        plan = replace(plan, description=dict(plan.description, suite=target))
        sources = dict(parent=plan.parent, reference=plan.reference)
        for name, arm in entry["arms"].items():
            if arm["program"]:
                patch = native.modules(parent, entry["location"], name, arm)
                require(patch and patch.keys() <= plan.parent.keys(), "wrong source")
                sources[name] = plan.parent | patch
        yield target, plan, sources


def _run(roots, scope, key, original):
    path = EV / scope
    task = read(path / "controls.json")["tasks"][key]
    entry = read(path / "frozen.json")["records"][key]
    repo = task["repo"].split("/")[1]
    require(repo in roots, "missing local repository")
    out = {}
    for target, plan, versions in _versions(roots[repo], task, entry):
        require(target in original and target not in out, "unknown target")
        same(runner.environment(plan), original[target]["parent"]["environment"])
        if target != SUBTEST:
            file = target.partition("::")[0]
            common = dict(plan.common)
            common[file] = extract(common[file], target)
            plan = replace(
                plan,
                common=common,
                description=dict(plan.description, tests=fingerprint(hashes(common))),
            )
        out[target] = {}
        for name, files in versions.items():
            same(fingerprint(hashes(files)), original[target][name]["source"])
            print(scope, key, target, name, flush=True)
            run = _unittest if target == SUBTEST else native._probe
            out[target][name] = run(plan, files)
    return out


def validate_group(target, runs, originals, arms):
    """Recheck source, exact test identity and outcomes without running any project code."""
    expected = {"parent", "reference", *arms}
    require(set(runs) == set(originals) == expected, "unmatched versions")
    backend = runner.DockerTestBackend(runner.PYTEST_IMAGE, limits=runner.LIMITS)
    for name, current in runs.items():
        original = originals[name]
        same(current["source"], original["source"])
        for field, value in (("image", runner.PYTEST_IMAGE), ("backend", backend.digest)):
            require(original[field] == current[field] == value, "test runner changed")
        same(current["environment"], runs["reference"]["environment"])
        if target == SUBTEST:
            require(
                original["status"] == "invalid_receipt"
                and current["environment"] == original["environment"]
                and current["probe"] == digest(PROBE),
                "wrong subtest probe",
            )
            same(validate_parts(current["result"]), validate_parts(runs["reference"]["result"]))
        else:
            require(
                original["status"] == "dependency_missing"
                and original["missing"] == "pretend"
                and current["status"] == "completed"
                and current["environment"] != original["environment"]
                and re.fullmatch("[a-f0-9]{64}", current["environment"])
                and all(type(current[k]) is int for k in ("total", "failed", "skipped"))
                and current["total"] == 1
                and current["failed"] in (0, 1)
                and current["skipped"] == 0
                and current["kind"] == ("AssertionError" if current["failed"] else "")
                and re.fullmatch(r"\d+\.\d+\.\d+", current["pytest"]),
                "incomplete or unrelated test",
            )
            same(current["suite"], fingerprint([target]))
            failed = current["failed"]
            same(current["failures"], [target] if failed else [])
            same(current["outcomes"], fingerprint([[target, "failed" if failed else "passed"]]))
    if target == SUBTEST:
        require(
            runs["reference"]["result"]["ok"] and not runs["parent"]["result"]["ok"],
            "unconfirmed subtest control",
        )


def audit(roots=None):
    """Only read the two frozen grades. Keep all diagnostic receipts in a separate file."""
    native.collect()
    trial.collect()
    return _inspect(roots)


def _inspect(roots=None):
    archive = read(OUTPUT) if roots is None else None
    saved = archive["groups"] if archive is not None else None
    if roots is None:
        require(type(saved) is dict, "missing diagnostic receipts")
        same(sorted(saved), sorted(CASES))
    inputs, groups, summary = {}, {}, {}
    for label, (targets, arms) in CASES.items():
        scope, key = label.split("-")
        original = read(EV / scope / "native.json")["results"][key]["groups"]
        inputs[label] = fingerprint(original)
        same(sorted(original), sorted(targets))
        runs = saved[label] if saved is not None else _run(roots, scope, key, original)
        groups[label] = runs
        same(sorted(runs), sorted(targets))
        for target in targets:
            validate_group(target, runs[target], original[target], arms)
        if targets == (SUBTEST,):
            summary[label] = {name: row["result"]["failed"] for name, row in runs[SUBTEST].items()}
        else:
            for arm in arms:
                require(native.verdict(runs, arm) in ("failed", "passed"), "unconfirmed controls")
            summary[label] = {
                name: sum(group[name]["failed"] for group in runs.values())
                for name in ("parent", "reference", *arms)
            }
    result = dict(original=inputs, groups=groups, failures=summary)
    if saved is not None:
        same(archive, result)
    return result


def notes(scope):
    """Human-readable diagnostic evidence, kept separate from official statuses."""
    require(scope in ("blind", "extension"), "diagnostic scope")
    data = _inspect()
    messages = {}
    for label, (targets, arms) in CASES.items():
        batch, key = label.split("-")
        if batch != scope:
            continue
        counts = data["failures"][label]
        if targets == (SUBTEST,):
            result = data["groups"][label][SUBTEST]["scoped"]["result"]
            types = sum(error == "TypeError" for _, error in result["parts"])
            text = (
                f"R5-02.2 通过了冻结的列表输入。上游改用迭代器时，"
                f"{len(result['parts'])} 个子用例中有 {types} 个抛出 TypeError。"
                "这份补丁不能交付。"
            )
        else:
            names = {"baseline": "R5-01", "reliable": "R5-02.1"}
            passed = "，".join(
                f"{names[k]} 通过 {len(targets) - counts[k]}/{len(targets)} 项" for k in arms
            )
            text = "仅抽取不依赖 pretend 的上游变更方法，" + passed + "。完整文件仍缺少依赖。"
        messages[key] = "另行诊断（不计分） · " + text
    return messages


def dashboard(scope):
    # Add only the display notes. Never expose a raw assertion, path or model response.
    result = {"blind": native.collect, "extension": trial.collect}[scope]()
    messages = notes(scope)
    for row in result["rows"]:
        if row["id"] in messages:
            row["diagnosis"] = messages[row["id"]]
    return result
