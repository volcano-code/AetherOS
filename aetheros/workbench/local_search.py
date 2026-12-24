"""Read-only project triage on committed, self-contained Python functions.

Public JSON examples become positional argument lists in the isolated runner.
No model or candidate is allowed to write to the project.
"""

import ast
import difflib

from aetheros.history import eleven_patch, fourteen as run, fourteen_score
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from . import local_execution as engine


def examples(rows):
    require(type(rows) is list and 2 <= len(rows) <= 16, "supply 2–16 public examples")
    require(
        all(
            isinstance(r, dict)
            and r.keys() == {"args", "expected"}
            and type(r["args"]) is list
            and len(r["args"]) <= 16
            for r in rows
        ),
        "invalid example",
    )
    args = [r["args"] for r in rows]
    require(len(set(map(run.fingerprint, args))) == len(args), "duplicate arguments")
    return args, [["value", r["expected"]] for r in rows]


def target(repo, issue, symbol=None):
    for cite in repo.search(issue):
        if symbol and symbol != cite["symbol"]:
            continue
        source = repo.files[cite["path"]]
        node = next(
            (
                s
                for s in ast.parse(source).body
                if isinstance(s, ast.FunctionDef)
                and s.name == cite["symbol"]
                and s.lineno == cite["start"]
            ),
            None,
        )
        if node and not node.decorator_list and node.body[0].lineno > node.lineno:
            return cite
    raise ValueError("no supported top-level function in first five search results")


def review(repo, cite, item, winner):
    """Recheck the full module. A successful isolated function alone cannot authorize a patch."""
    text = repo.files[cite["path"]].decode()
    lines = text.split("\n")
    require(
        "\n".join(lines[cite["start"] - 1 : cite["end"]]) == item.source
        and digest(item.source.encode()) == cite["sha256"],
        "stale function",
    )
    lines[cite["start"] - 1 : cite["end"]] = winner.code.split("\n")
    updated = "\n".join(lines)
    eleven_patch.check(text, updated, cite)
    patch = "".join(
        difflib.unified_diff(
            text.splitlines(True),
            updated.splitlines(True),
            "a/" + cite["path"],
            "b/" + cite["path"],
        )
    )
    require(patch and len(patch.encode()) <= 16384, "invalid patch")
    return patch


async def propose(repo, issue, rows, profile=None, root=None, symbol=None):
    require(isinstance(issue, str) and 0 < len(issue.encode()) <= 700, "invalid issue")
    inputs, expected = examples(rows)
    cite = target(repo, issue, symbol)
    source = repo.excerpt(cite)
    proofs = engine.read(cite, source)
    driver = "return " + cite["symbol"] + "(*x)\n"
    parent = run.ft.trace(source, driver, inputs)
    require(
        all(
            r["value"][0] != "error"
            or r["value"][1] not in ("NameError", "ImportError", "ModuleNotFoundError")
            for r in parent
        ),
        "function requires external dependencies",
    )
    require(
        0 < len(run.ft.failures(parent, expected)) < len(inputs),
        "need a failing and a passing example",
    )
    item = run.Public(source, repo.revision, issue, [], inputs, expected, parent, driver)

    def execute(opt, index):
        return run.ft.trace(opt.code, driver, inputs)

    if profile:
        client = run.models.transport(profile, root)
        async with client.session(profile.arm) as (complete, session):
            turn = await complete(item.prompt())
        require(
            session["removed"] and session["exited"] and session["version"] == turn["version"],
            "unclean session",
        )
        record, winner = run.solve(item, client, profile.arm, turn, execute)
        record["session"] = session
    else:
        record, winner = fourteen_score.baseline(item, execute)
    report = dict(
        issue=issue,
        scope="public_function_only",
        citation=cite,
        reads=proofs,
        parent=parent,
        rank=item.rank,
        search=record,
        status="no_public_pass",
    )
    if winner:
        try:
            report["patch"] = review(repo, cite, item, winner)
        except ValueError as exc:
            report.update(status="module_rejected", reason=str(exc)[:96])
        else:
            report.update(status="needs_review")
    return report
