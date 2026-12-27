"""Exercise the full linked job and test approval on a new disposable Git fixture only."""

import argparse
import json
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.approvals.cli import open_credentials
from aetheros.history.admission import require, save_new
from aetheros.workbench.local_jobs import LocalJobs
from aetheros.workbench.local_repository import git
from aetheros.workbench.queue import WorkQueue

FILES = {
    "orders.py": "from fees import fee as cost\n\ndef invoice(amount):\n    return amount - cost(amount)\n",
    "fees.py": "def fee(amount):\n    return amount * 2\n",
    "tests/test_invoice.py": "from orders import invoice\nfrom fees import fee\n\ndef test_invoice():\n    assert invoice(7) == 28\n\ndef test_fee():\n    assert fee(9) == 27\n",
}
ISSUE = (
    "Invoice total is negative. The invoice should add the fee to the original amount, "
    "and the fee itself should be three times the amount instead of double. Correct both calculations."
)
EXAMPLES = [dict(args=[2], actual=-2, expected=8), dict(args=[0], actual=0, expected=0)]


def fixture(path):
    path.mkdir()
    git(path, "init", "-q", "--template=")
    (path / "tests").mkdir()
    for name, data in FILES.items():
        (path / name).write_text(data)
    git(path, "add", ".")
    git(
        path,
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=example@example.invalid",
        "commit",
        "-qm",
        "orders",
    )
    (path / "fees.py").write_text("uncommitted\n")


def exercise(
    root, model, extended=False, statement=False, expression=False, *, compact=False, guided=False
):
    path = root / "billing"
    fixture(path)
    private = root / "private"
    private.mkdir(mode=0o700)
    store, credentials = open_credentials(private)
    with store:
        who = credentials.authenticate(credentials.issue("demo:operator").token)
        jobs = LocalJobs(WorkQueue(credentials), [path])
        (repo,) = jobs.repos.values()

        def wait(body):
            jobs.submit(who, body)
            while jobs.active is not None:
                time.sleep(0.3)
            return jobs.snapshot(who)["jobs"][0]

        req = dict(
            action="guided"
            if guided
            else "compact"
            if compact
            else "expression"
            if expression
            else "statement"
            if statement
            else "extended"
            if extended
            else "linked",
            repo=repo.key,
            issue=ISSUE,
            id=uuid4().hex,
            model=model,
            examples=json.dumps(EXAMPLES),
        )
        job = wait(req)
        if job["status"] == "review":
            job = wait(dict(action="test", id=job["id"], binding=job["binding"]))
        require(
            (path / "fees.py").read_text() == "uncommitted\n"
            and (path / "orders.py").read_text() == FILES["orders.py"],
            "working files changed",
        )
        return job


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=["q8", "r32", "coder"], default="q8")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--statement", action="store_true")
    modes.add_argument("--expression", action="store_true")
    modes.add_argument("--compact", action="store_true")
    modes.add_argument("--guided", action="store_true")
    modes.add_argument("--extended", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require(not args.output.exists(), "use a new output path")
    with TemporaryDirectory() as tmp:
        job = exercise(
            Path(tmp),
            args.model,
            args.extended,
            args.statement,
            args.expression,
            compact=args.compact,
            guided=args.guided,
        )
    save_new(args.output, job)
    print(job["status"])
    require(job["status"] == "passed", "fixture not repaired")
