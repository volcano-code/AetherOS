"""Offline historical functions and differential observations, independent of model output."""
import ast
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent, indent
from uuid import uuid4

from aetheros.testing.backend import DockerTestBackend
from aetheros.workbench.local_repository import git

from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .admit_runner import fingerprint
from .snapshot import digest
from .thirteen_cases import CASES

PREAMBLE = """from __future__ import annotations
import os, re, json
from types import SimpleNamespace as N
"""

HARNESS = '''
import unittest, contextlib, io, json

class Runner(unittest.TestCase):
    def test_cases(self):
        out=[]
        for x in rows:
            scope={}
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                exec(program,scope)
                try:
                    outcome=["value",scope["observe"](x)]
                except Exception as exc:
                    outcome=["error",type(exc).__name__]
            out.append(outcome)
        print(json.dumps(out,allow_nan=False))
'''


def function(root, task, fixed=False):
    revision = task["fixed" if fixed else "parent"]
    if fixed:
        parent = git(root, "rev-parse", revision+"^").decode().strip()
        require(parent == task["parent"], "unrelated revisions")
    blob = git(root, "cat-file", "blob", revision+":"+task["path"])
    raw = blob.decode()
    node, = [f for f in ast.walk(ast.parse(raw)) if isinstance(f, ast.FunctionDef)
             and f.name == task["symbol"] and f.lineno == task["lines"][int(fixed)]]
    text = dedent("\n".join(raw.split("\n")[node.lineno-1:node.end_lineno]))
    require(len(text.encode()) <= 3072, "oversized target")
    return text, dict(blob=digest(blob), source=digest(text.encode()))


def observe(text, driver, rows):
    program = PREAMBLE + text + "\n\ndef observe(x):\n" + indent(driver, "    ")
    harness = f"program={program!r}\nrows={rows!r}\n"+HARNESS
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/"snapshot"
        tests = root/"tests"
        tests.mkdir(parents=True)
        for name, data in [("__init__.py", ""), ("test_suite.py", harness)]:
            (tests/name).write_text(data)
            (tests/name).chmod(0o444)
        root.chmod(0o755)
        tests.chmod(0o755)
        result = DockerTestBackend(PYTEST_IMAGE).run(run_id=str(uuid4()), snapshot_root=root)
    require(result.termination_confirmed and result.cleanup_confirmed, "unclean runner")
    require(result.status == "passed", "runner error: "+result.status)
    out = json.loads(result.stdout)
    require(type(out) is list and len(out) == len(rows)
            and all(type(x) is list and len(x) == 2 and x[0] in ("value", "error") for x in out),
            "invalid runner observations")
    return out


def split(case, old, new):
    require(len(old) == len(new) == len(case.rows) == len(set(map(fingerprint, case.rows))), "bad rows")
    changed = [i for i in range(len(old)) if fingerprint(old[i]) != fingerprint(new[i])]
    stable = [i for i in range(len(old)) if i not in changed]
    public = changed[:2]+stable[:1]
    require(len(changed) >= 3 and len(old)-len(public) >= 5, "insufficient independent witnesses")
    return public, [i for i in range(len(old)) if i not in public]


def control(root, task):
    case = CASES[task["id"]]
    old, a = function(root, task)
    new, b = function(root, task, True)
    before = observe(old, case.driver, case.rows)
    after = observe(new, case.driver, case.rows)
    public, hidden = split(case, before, after)
    return dict(parent=a, fixed=b, before=before, after=after, public=public, hidden=hidden)
