"""R4-12 bridge. Treat repository input as data until a specific test decision."""
import asyncio
import json
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from uuid import uuid4

from aetheros.history import eleven_agent, eleven_model, eleven_patch, evidence_read, ten_model
from aetheros.history.admit_catalog import PYTEST_IMAGE
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.proposal_runtime import AdmissionError, _control
from aetheros.testing.backend import DockerTestBackend
from . import anchored


def models():
    result = []
    try:
        images = {eleven_model.local.q.IMAGE, evidence_read.locator.MCP_IMAGE}
        with TemporaryDirectory() as home:
            available = all(_control(home, "image", "inspect", "--format={{.Id}}", pin) == pin.encode()
                            for pin in images)
    except (OSError, AdmissionError, TimeoutExpired):
        available = False
    for arm, (name, pin) in eleven_model.PROFILES.items():
        try:
            eleven_model._mounts(arm)
            ready = available
        except (ValueError, KeyError, OSError):
            ready = False
        result.append(dict(id=arm, name=name, manifest=pin, ready=ready))
    return result


def read(cite, text):
    if digest(text.encode()) != cite["sha256"]:
        raise ValueError("wrong function bytes")
    proofs, seen = [], set()
    with TemporaryDirectory(prefix="repo-evidence-") as tmp:
        rest = text
        while rest:
            part = rest.encode()[:1024].decode("utf-8", errors="ignore")
            ref = dict(cite, part=len(proofs), function_digest=cite["sha256"], sha256=digest(part.encode()))
            proof = evidence_read.read(ref, part, Path(tmp)/str(len(proofs)))
            evidence_read.verify(ref, part, proof, seen)
            proofs.append(proof)
            rest = rest[len(part):]
    return proofs


def request(issue, text, feedback):
    code = "\n".join(f"{n}|{line}" for n, line in enumerate(text.split("\n"), 1))
    context = dict(issue=issue, function=code)
    if feedback:
        context["previous_failure"] = feedback
    item = ten_model.obj(at=dict(type="string"), new=dict(type="string"))
    prompt = dict(stage="correct" if feedback else "edit",
                  system=eleven_agent.SYSTEM + (" Correct the previous failure on the original code. "
                                                "Do not repeat that edit." if feedback else ""),
                  context=json.dumps(context, ensure_ascii=False),
                  schema=ten_model.obj(edits=dict(type="array", items=item, maxItems=4)))
    return prompt


async def infer(prompt, arm):
    eleven_model.payload(prompt, arm)
    async with eleven_model.session(arm) as (complete, session):
        turn = await complete(prompt)
    if not (session["removed"] and session["exited"] and session["version"] == turn["version"]):
        raise ValueError("incomplete session")
    return turn


def propose(repo, job):
    cite = job["citation"]
    text = repo.excerpt(cite)
    proofs = read(cite, text)
    prompt = anchored.request(job["issue"], repo.files[cite["path"]], cite, job.get("feedback"))
    turn = asyncio.run(infer(prompt, job["model"]))
    edits, error = anchored.response(prompt, turn, job["model"])
    return dict(proofs=proofs, turn=turn, edits=edits, error=error, editor="anchored-v1")


def render(repo, cite, edits):
    # The frozen editor expects a src/ prefix. Only change the two generated
    # diff headers back to the real Git path, never rewrite user code.
    path = cite["path"]
    module, diff, _ = eleven_patch.render(repo.files[path], dict(cite, path="src/"+path), edits)
    _, _, body = diff.decode().split("\n", 2)
    return module, f"--- a/{path}\n+++ b/{path}\n"+body


# Only interpreted inside the pinned networkless Docker test backend. The
# outer unittest harness owns the process; pytest collects both test styles.
HARNESS = r'''
import contextlib
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import sys
import unittest


class Capture:
    def __init__(self):
        self.calls = []
        self.errors = []
        self.skips = []
        self.detail = ""

    def pytest_runtest_logreport(self, report):
        if report.skipped:
            self.skips.append(report.nodeid)
        elif report.when == "call":
            self.calls.append(report.nodeid)
            if report.failed:
                self.errors.append(report.nodeid)
                if not self.detail:
                    self.detail = report.nodeid[:120] + " " + str(report.longrepr)[-320:]
        elif report.failed:
            self.errors.append(report.nodeid)


class Runner(unittest.TestCase):
    def test_project(self):
        os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        sys.path.insert(0, "/opt/testdeps")
        import pytest
        import tests
        os.chdir("project")
        root = Path.cwd()
        tests.__path__ = [str(root/"tests")]
        sys.path[:0] = [str(root/"src"), str(root)]
        c = Capture()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            status = int(pytest.main(["-q", "--assert=plain", "-p", "no:cacheprovider", "tests"], plugins=[c]))
        ids = sha256(json.dumps(sorted(c.calls)).encode()).hexdigest()
        print(json.dumps(dict(exit=status, total=len(c.calls), failed=len(c.errors),
                              skipped=len(c.skips), suite=ids, detail=c.detail)))
'''


def run_tests(repo, path, module):
    backend = DockerTestBackend(PYTEST_IMAGE)
    with TemporaryDirectory(prefix="local-tests-") as tmp:
        root = Path(tmp)/"input"
        files = {"project/"+key: value for key, value in repo.files.items()}
        files["project/"+path] = module
        files.update({"tests/__init__.py": b"", "tests/test_suite.py": HARNESS.encode()})
        for key, content in files.items():
            target = root/key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            target.chmod(0o444)
        for folder in [root, *root.rglob("*")]:
            if folder.is_dir():
                folder.chmod(0o755)
        result = backend.run(run_id=str(uuid4()), snapshot_root=root)
    if not result.termination_confirmed or not result.cleanup_confirmed:
        raise RuntimeError("unconfirmed cleanup")
    if result.status != "passed":
        raise ValueError("test backend failed")
    stats = json.loads(result.stdout)
    if (type(stats) is not dict or set(stats) != {"total", "failed", "skipped", "exit", "suite", "detail"}
            or not all(type(stats[k]) is int and stats[k] >= 0 for k in ("total", "failed", "skipped", "exit"))
            or stats["total"] == 0 or stats["exit"] not in (0, 1)
            or bool(stats["exit"]) != bool(stats["failed"]) or not isinstance(stats["detail"], str)
            or len(stats["detail"]) > 450 or not isinstance(stats["suite"], str) or len(stats["suite"]) != 64):
        raise ValueError("missing test results")
    return dict(stats, run=result.run_id, duration_ms=result.duration_ms, backend=backend.digest,
                module=digest(module), image=PYTEST_IMAGE)


def binding(repo, job, module, patch):
    return fingerprint(dict(repo=repo.key, id=job["id"], round=job["round"], model=job["model"],
                            source=job["citation"], issue=job["issue"], module=digest(module),
                            patch=digest(patch.encode()), backend=DockerTestBackend(PYTEST_IMAGE).digest,
                            harness=digest(HARNESS.encode())))
