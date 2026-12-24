"""Execution spectra from public witnesses only. No project code runs in this process."""

import ast
import json
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from uuid import uuid4

from aetheros.testing.backend import DockerTestBackend
from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .admit_runner import fingerprint
from .thirteen_oracle import PREAMBLE

HARNESS = """
import contextlib, io, json, sys, unittest

class Trace(unittest.TestCase):
    def test_trace(self):
        result=[]
        for x in rows:
            scope={}
            events=[]
            def trace(frame,event,arg):
                if event=="call" and frame.f_code.co_filename=="target":return trace
                if frame.f_code.co_filename=='target' and event in ('line','exception','return'):
                    if len(events)<256:
                        events.append([frame.f_lineno,event,type(arg[1]).__name__ if event=='exception' else ''])
                    return trace
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                exec(setup,scope)
                exec(compile(source,'target','exec',flags=__import__('__future__').annotations.compiler_flag),scope)
                sys.settrace(trace)
                try:
                    value=['value',scope['observe'](x)]
                except Exception as exc:
                    value=['error',type(exc).__name__]
                finally:
                    sys.settrace(None)
            result.append(dict(events=events,value=value))
        print(json.dumps(result,allow_nan=False))
"""


def trace(text, driver, rows):
    setup = PREAMBLE + "\ndef observe(x):\n" + indent(driver, "    ")
    code = f"setup={setup!r}\nsource={text!r}\nrows={rows!r}\n" + HARNESS
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "input"
        folder = root / "tests"
        folder.mkdir(parents=True)
        for name, content in [("__init__.py", ""), ("test_trace.py", code)]:
            (folder / name).write_text(content)
            (folder / name).chmod(0o444)
        for p in (root, folder):
            p.chmod(0o755)
        result = DockerTestBackend(PYTEST_IMAGE).run(run_id=str(uuid4()), snapshot_root=root)
    require(
        result.termination_confirmed and result.cleanup_confirmed and result.status == "passed",
        "trace backend incomplete",
    )
    traces = json.loads(result.stdout)
    require(
        len(rows) == len(traces) and all(0 < len(r["events"]) < 256 for r in traces),
        "trace incomplete",
    )
    return traces


def failures(observed, expected):
    return [
        i
        for i, (r, y) in enumerate(zip(observed, expected, strict=True))
        if fingerprint(r["value"]) != fingerprint(y)
    ]


def localize(text, observed, expected):
    """Ochiai statement ranking with exception/exit tie breaks. Map continuations to statement starts."""
    nodes = [
        s
        for s in ast.walk(ast.parse(text))
        if isinstance(s, ast.stmt) and not isinstance(s, ast.FunctionDef)
    ]
    owners = {}
    for s in sorted(nodes, key=lambda s: s.end_lineno - s.lineno, reverse=True):
        for i in range(s.lineno, s.end_lineno + 1):
            owners[i] = s.lineno
    by_line = {}
    bad = set(failures(observed, expected))
    for idx, row in enumerate(observed):
        visited = set()
        for line, event, _ in row["events"]:
            if line not in owners:
                continue
            at = owners[line]
            slot = by_line.setdefault(at, dict(at=at, failing=0, passing=0, exceptions=0, exits=0))
            if at not in visited:
                slot["failing" if idx in bad else "passing"] += 1
                visited.add(at)
            if idx in bad and event != "line":
                slot["exceptions" if event == "exception" else "exits"] += 1
    for slot in by_line.values():
        total = slot["failing"] + slot["passing"]
        slot["score"] = round(slot["failing"] / sqrt(max(1, len(bad)) * total), 6)
    return sorted(
        (x for x in by_line.values() if x["failing"]),
        key=lambda x: (-x["score"], -x["exceptions"], -x["exits"], x["at"]),
    )
