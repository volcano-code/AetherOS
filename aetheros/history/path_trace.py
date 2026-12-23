"""Trace only the public parent reproduction in an isolated, networkless test container.

No reference implementation, private input, stack locals or return values captured.
One lightweight trace per case. If tracing changes a result it cannot guide selection.
"""
from uuid import UUID

from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner, function_search as fs, ten_patch
from .admission import require
from .admit_catalog import PYTEST_IMAGE

TRACE = """
import json as _json
import os as _os
import sys as _sys
_base = _os.getcwd() + "/"
def _hook(frame, event, arg):
    if event not in ("line", "exception"):
        return _hook
    fn = frame.f_code
    path = fn.co_filename
    if not path.startswith(_base):
        return _hook
    relative = path[len(_base):]
    if relative not in _permitted:
        return _hook
    record = (relative, fn.co_name, fn.co_firstlineno, frame.f_lineno, event)
    if record not in _seen and len(_path) < 60:
        _path.append(record)
        _seen.add(record)
    return _hook

observations = []
for _input in _samples:
    _path, _seen = [], set()
    _sys.settrace(_hook)
    try:
        _actual = _json.dumps(call(_input), sort_keys=True, ensure_ascii=False,
                             allow_nan=False, separators=(",", ":"))
    except Exception as _error:
        _actual = "error:" + type(_error).__name__
    finally:
        _sys.settrace(None)
    observations.append([_actual, _path])
"""


def inputs(task, script, stubs, public):
    # Reproduce the public fixture exactly. Adding four context modules to the import
    # path can shadow stubs. The resulting trace is a strong file hint, not blind search.
    head = f"_samples = {public!r}\n_permitted = {sorted(task.files)!r}\n"
    code = (head + script.rstrip() + "\n" + TRACE).encode()
    return {**runner.envelope(()), **stubs, task.target: task.files[task.target], "independent.py": code}


def capture(case, task, parent):
    samples = [x for x, _ in case.examples["public"]]
    require([canonical_json(x) for x in samples] == [e["input"] for e in parent["examples"]],
            "unexpected public inputs")
    files = inputs(task, case.script, case.stubs, samples)
    value, receipt = runner.execute(PYTEST_IMAGE, files, task.target)
    require(len(value) == len(samples), "missing trace")
    observed, paths = zip(*value, strict=True)
    return dict(receipt, backend=DockerTestBackend(PYTEST_IMAGE).digest, paths=paths,
                public_sha256=parent["collection_sha256"], outputs=list(observed),
                files_sha256=runner.fingerprint(runner.hashes(files)))


def inspect_trace(task, parent, trace, seen):
    key = trace["run_id"]
    require(UUID(key).version == 4 and key not in seen and trace["public_sha256"] == parent["collection_sha256"]
            and trace["backend"] == DockerTestBackend(PYTEST_IMAGE).digest
            and type(trace["duration_ms"]) is int and trace["duration_ms"] >= 0
            and len(trace["paths"]) == len(trace["outputs"]) == len(parent["examples"]), "trace receipt")
    seen.add(key)
    for path in trace["paths"]:
        require(len(path) <= 60, "trace budget")
        for filename, name, first, line, event in path:
            require(filename in task.files and type(name) is str and type(first) is type(line) is int
                    and 0 < first <= line and event in {"line", "exception"}, "trace scope")
    return trace["outputs"] == [e["actual"] for e in parent["examples"]]


def locate(task, parent, trace):
    """Prefer functions on failing paths. Use static hybrid ordering to break coverage ties."""
    lexical = fs.search(task.files, task.revision, task.issue, k=20, hybrid=True)
    terms = fs._terms(fs._tokens(task.issue))
    docs = list(fs._functions(task.files, task.revision, terms))
    seen = set()
    consistent = inspect_trace(task, parent, trace, seen)
    options = []
    for doc in docs:
        hit = doc.cite
        path = hit["path"]
        name = hit["symbol"].split(".")[-1]
        counts = []
        exceptions = 0
        for events in trace["paths"]:
            runs = [(line, event) for file, symbol, first, line, event in events
                    if file == path and symbol == name and first <= hit["function_start"]
                    and hit["start"] <= line <= hit["end"]]
            counts.append([n for n, e in runs if e == "line"])
            exceptions += sum(e == "exception" for _, e in runs)
        failed = [rows for rows, p in zip(counts, parent["examples"], strict=True) if not p["passed"]]
        covered = sum(bool(x) for x in failed) if consistent else 0
        rank = lexical.index(hit) + 1 if hit in lexical else 1000
        if not covered and rank == 1000:
            continue
        try:
            ten_patch.context(task.files[path], hit)
        except ValueError:
            continue
        score = (covered, int(bool(exceptions) and consistent), -rank, sum(map(len, failed)) if consistent else 0)
        options.append((score, hit, counts if consistent else []))
    require(options, "no complete function")
    options.sort(key=lambda x: x[0], reverse=True)
    score, cite, paths = options[0]
    return dict(selected=cite, paths=paths, used_trace=bool(score[0]), consistent=consistent,
                candidates=[h for _, h, _ in options[:5]], static_rank=None if score[2] == -1000 else -score[2])
