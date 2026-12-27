"""Run disjoint native checks in separate disposable test containers.

The complete collection is bound on each invocation, even when only one parameter case runs.
Neither reference code nor a configurable command is added to a candidate's test tree.
"""

import ast
from dataclasses import replace
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger import canonical_json
from . import native_snapshot as snapshots, native_tests as tests
from .local_repository import Repository

PROBE = Path(__file__).with_name("partition_probe.py").read_bytes()
SHA = re.compile(r"[0-9a-f]{64}")
METHOD = re.compile(r"tests/[\w/]+\.py(?:::\w+){1,2}", re.ASCII)


def plan_for(spec, revision, suite, dependencies):
    base = Repository.open(spec)
    path = str(spec).split("::")[0]
    require(re.fullmatch("[0-9a-f]{40}", revision), "pin the test revision")
    ref = Repository.open(path + "::" + revision) if revision != base.revision else base
    reg = snapshots.Registry(
        {base.key: spec, ref.key: path + "::" + revision}, [base, ref], dependencies
    )
    if suite in reg.selectors(ref.key):
        return reg.compare(base.key, ref.key, suite)
    # Some unittest suites have hundreds of unrelated classes in one file.
    file, _, name = suite.partition("::")
    require(
        snapshots.TEST.fullmatch(file)
        and file in ref.files
        and re.fullmatch(r"[A-Za-z_]\w*", name, re.ASCII),
        "unsupported suite",
    )
    classes = [
        c
        for c in ast.parse(ref.files[file].decode()).body
        if isinstance(c, ast.ClassDef) and c.name == name
    ]
    require(
        len(classes) == 1
        and any(
            isinstance(x, ast.FunctionDef) and x.name.startswith("test") for x in classes[0].body
        ),
        "unknown test class",
    )
    plan = reg.compare(base.key, ref.key, file)
    return replace(plan, description=dict(plan.description, suite=suite))


def indices(keep, total):
    require(type(total) is int and 0 < total <= 10000, "no collection")
    if keep is None:
        return list(range(total))
    require(
        type(keep) is list
        and keep
        and all(type(i) is int and 0 <= i < total for i in keep)
        and sorted(set(keep)) == keep,
        "invalid native partition",
    )
    return keep


def summarize(row, keep):
    require(
        type(row) is dict and set(row) == tests.FIELDS | {"sub", "collection"}, "protocol changed"
    )
    all_nodes = row["collection"]
    require(
        type(all_nodes) is list
        and all(type(x) is str and 0 < len(x) <= 2048 for x in all_nodes)
        and len(set(all_nodes)) == len(all_nodes),
        "duplicate or unknown test",
    )
    runs = indices(keep, len(all_nodes))
    items = [all_nodes[i] for i in runs]
    require(
        row["items"] == items
        and type(row["calls"]) is list
        and all(
            type(x) is list and len(x) == 2 and x[1] in ("passed", "failed") for x in row["calls"]
        )
        and [x[0] for x in row["calls"]] == items,
        "missing or reordered outcomes",
    )
    children = {name: [] for name in items}
    require(type(row["sub"]) is list and len(row["sub"]) <= 10000, "invalid subtest receipt")
    for sub in row["sub"]:
        require(
            type(sub) is list
            and len(sub) == 3
            and type(sub[0]) is str
            and sub[0] in children
            and type(sub[1]) is str
            and SHA.fullmatch(sub[1])
            and sub[2] in ("passed", "failed"),
            "invalid or skipped subtest",
        )
        children[sub[0]].append(sub[1:])
    calls = []
    nodes = []
    for name, result in row["calls"]:
        attrs = children[name]
        if any(outcome == "failed" for _, outcome in attrs):
            result = "failed"
        calls.append([name, result])
        title = name.split("[", 1)[0]
        nodes.append(
            dict(
                digest=fingerprint(name),
                name=title if METHOD.fullmatch(title) else "",
                sub=[k for k, _ in attrs],
            )
        )
    folded = tests._summary(dict({k: row[k] for k in tests.FIELDS}, calls=calls))
    require(folded["status"] == "completed", "collection or execution incomplete")
    failed = [i for i, (_, status) in zip(runs, calls, strict=True) if status == "failed"]
    return dict(
        folded,
        collection=fingerprint([fingerprint(x) for x in all_nodes]),
        nodes=nodes,
        selected=runs,
        collected=len(all_nodes),
        failed_indices=failed,
        subtests=len(row["sub"]),
        suite=fingerprint(nodes),
        outcomes=fingerprint([nodes, failed, [item[1:] for item in row["sub"]]]),
    )


def backend():
    return tests.DockerTestBackend(tests.PYTEST_IMAGE, limits=tests.LIMITS)


def environment(plan, keep):
    return fingerprint(
        dict(engine=tests.environment(plan), plan=plan.binding, probe=digest(PROBE), selection=keep)
    )


def bind_run(plan, sources, keep, summary, run_id, duration):
    return dict(
        summary,
        run=run_id,
        source=fingerprint(hashes(sources)),
        image=tests.PYTEST_IMAGE,
        backend=backend().digest,
        environment=environment(plan, keep),
        duration_ms=duration,
        cleaned=True,
        exited=True,
    )


def verify_run(plan, sources, keep, row):
    verify_receipt(plan, fingerprint(hashes(sources)), keep, row)


def verify_receipt(plan, source, keep, row):
    require(
        row["status"] == "completed"
        and row["cleaned"] is True
        and row["exited"] is True
        and type(row["duration_ms"]) is int
        and row["duration_ms"] >= 0
        and str(UUID(row["run"])) == row["run"]
        and row["backend"] == backend().digest
        and row["image"] == tests.PYTEST_IMAGE
        and SHA.fullmatch(source)
        and row["source"] == source
        and row["environment"] == environment(plan, keep),
        "wrong native execution",
    )
    active = indices(keep, row["collected"])
    nodes = row["nodes"]
    failures = row["failed_indices"]
    require(
        type(nodes) is list
        and len(nodes) == len(active)
        and row["selected"] == active
        and type(row["total"]) is int
        and row["total"] == len(active)
        and row["suite"] == fingerprint(nodes)
        and row["skipped"] == 0
        and not row.get("deselected")
        and re.fullmatch(r"\d+\.\d+\.\d+", row["pytest"])
        and SHA.fullmatch(row["collection"])
        and SHA.fullmatch(row["outcomes"])
        and type(failures) is list
        and all(type(i) is int and i in active for i in failures)
        and failures == sorted(set(failures))
        and type(row["failed"]) is int
        and row["failed"] == len(failures)
        and all(
            set(n) == {"name", "digest", "sub"}
            and SHA.fullmatch(n["digest"])
            and (n["name"] == "" or METHOD.fullmatch(n["name"]))
            and type(n["sub"]) is list
            and all(SHA.fullmatch(s) for s in n["sub"])
            for n in nodes
        )
        and row["subtests"] == sum(len(n["sub"]) for n in nodes)
        and len({n["digest"] for n in nodes}) == len(nodes),
        "missing or inconsistent native results",
    )
    titles = {
        n["name"] for idx, n in zip(active, nodes, strict=True) if idx in failures and n["name"]
    }
    require(row["failures"] == sorted(titles)[:12], "unbound failure names")
    if keep is None:
        require(row["collection"] == fingerprint([n["digest"] for n in nodes]), "wrong discovery")


def stage(plan, sources, keep, root):
    tests.stage(plan, sources, root)
    script = root / "tests/test_native.py"
    script.rename(root / "tests/_host.py")
    for file, data in ((script, PROBE), (root / "selected.json", canonical_json(keep).encode())):
        with file.open("xb") as f:
            f.write(data)
        file.chmod(0o444)


def run(plan, sources, keep):
    """A missing container response never grants a retry or a pass."""
    worker = backend()
    run_id = str(uuid4())
    with TemporaryDirectory(prefix="partition-") as temp:
        root = Path(temp) / "input"
        stage(plan, sources, keep, root)
        result = worker.run(run_id=run_id, snapshot_root=root)
    require(
        result.run_id == run_id
        and result.backend_digest == worker.digest
        and result.image_id == tests.PYTEST_IMAGE
        and result.termination_confirmed
        and result.cleanup_confirmed,
        "unconfirmed native job",
    )
    if result.status in ("timed_out", "output_limit"):
        return dict(
            status=result.status,
            run=run_id,
            duration_ms=result.duration_ms,
            cleaned=True,
            exited=True,
        )
    require(result.status == "passed", "runner failed")
    report = summarize(parse_protocol_json(result.stdout.encode()), keep)
    row = bind_run(plan, sources, keep, report, run_id, result.duration_ms)
    verify_run(plan, sources, keep, row)
    return row
