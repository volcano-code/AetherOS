"""Descriptive upstream overlap and cumulative gains, strictly after both seals."""

import ast
from collections import Counter
from difflib import SequenceMatcher
from textwrap import dedent

from aetheros.workbench import atomic_edit, causal_agent, causal_prompt, grounded_revision
from aetheros.workbench.local_repository import Repository
from . import causal_study as study, causal_report as report
from .admission import require
from .fourteen_score import same

KINDS = {
    "no_location": "未定位",
    "unpaired": "无法对齐",
    "unchanged": "范围内无可比变化",
    "inserted": "仅插入",
    "changed": "有原语句变化",
}
NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
SUITES = ("body", "orelse", "finalbody", "handlers", "cases")


def find(source, symbol):
    tree = ast.parse(source)
    scope, _, name = symbol.rpartition(".")
    containers = (
        [tree]
        if not scope
        else [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == scope]
    )
    matches = [
        f for node in containers for f in node.body if isinstance(f, NESTED[:2]) and f.name == name
    ]
    if len(matches) != 1:
        return None
    f = matches[0]
    return dedent("\n".join(source.split("\n")[f.lineno - 1 : f.end_lineno]))


def _features(source):
    fn = atomic_edit.function(source)
    items = []

    def visit(node):
        number = (node.pattern if isinstance(node, ast.match_case) else node).lineno
        head = type(node)(
            **{field: ([] if field in SUITES else value) for field, value in ast.iter_fields(node)}
        )
        items.append((number, ast.dump(head)))
        if not isinstance(node, NESTED):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
                    visit(child)

    for stmt in fn.body[int(ast.get_docstring(fn) is not None) :]:
        visit(stmt)
    repeats = Counter(n for n, _ in items)
    return sorted((i, signature) for i, signature in items if repeats[i] == 1)


def diff(original, reference, tag):
    old, new = map(_features, (original, reference))
    match = SequenceMatcher(None, [v for _, v in old], [v for _, v in new], autojunk=False)
    changed = []
    inserted = 0
    for action, i, j, a, b in match.get_opcodes():
        if action in ("delete", "replace"):
            changed.extend(f"{tag}:{n}" for n, _ in old[i:j])
        if action == "insert":
            inserted += b - a
    return changed, inserted


def _choices(repo, ticket, hit, sources, first):
    # Recreate exactly the public request offered before any edit.
    profile = causal_agent.Profile(
        sources,
        hit["observations"],
        ticket.expected,
        ticket.issue,
        aliases={"B": hit.get("edge", {}).get("name")},
    )
    grounded = dict(hit, grounding=causal_agent.previous._ground(repo, hit, sources))
    request = causal_prompt.request("diagnose", profile, ticket, sources, grounded, [], None)
    client = study.prior.long_agent.transport(study.MODEL)
    same(
        study.fingerprint(client.payload(request, study.MODEL.arm)), first["turn"]["request_sha256"]
    )
    return request["schema"]["properties"]["at"]["enum"]


def reference(roots, item, task, hit, entry):
    cue = dict(kind="no_location", choices=[], changed=[], inserted=0, functions={})
    if not hit:
        return cue
    repo, ticket = study.prior.base.protocol.inputs(roots, item)
    sources = atomic_edit.sources(repo, hit["sites"])
    first = entry["arms"]["causal"]["attempts"][0]
    cue["choices"] = _choices(repo, grounded_revision.ground(ticket, hit), hit, sources, first)
    fixed = Repository.open(str(roots[item["repo"]]) + "::" + task["fixed"])
    for tag, site in hit["sites"].items():
        path = site["path"]
        source = fixed.files.get(path, b"").decode()
        peer = find(source, site["symbol"])
        if peer is None:
            cue.update(kind="unpaired", changed=[], inserted=0)
            return cue
        cue["functions"][tag] = [study.digest(s.encode()) for s in (sources[tag], peer)]
        lines, inserted = diff(sources[tag], peer, tag)
        cue["changed"].extend(lines)
        cue["inserted"] += inserted
    cue["kind"] = "changed" if cue["changed"] else "inserted" if cue["inserted"] else "unchanged"
    return cue


def overlap(cue, trial):
    target = set(cue["changed"])
    allowed = cue["choices"]
    plans = trial["focus"]
    result = Counter({cue["kind"]: 1})
    if cue["kind"] != "changed":
        require(not target, "unpaired statements")
        return result
    require(allowed and plans and target, "missing first diagnostic")
    valid = [p for p in plans if p]
    result.update(
        choice=int(bool(target.intersection(allowed))),
        ranked=int(allowed[0] in target),
        first=int(plans[0] in target),
        last=int(bool(valid) and valid[-1] in target),
    )
    for name, attempts in trial["runs"].items():
        result[name] = int(bool(target.intersection(attempts)))
    if len(valid) == 2:
        a, b = (v in target for v in valid)
        result.update(reassessed=1, moved_in=int(b and not a), moved_out=int(a and not b))
    return result


def rounds(edits, passed):
    require(not passed or edits and edits[-1]["status"] == "public_pass", "unverified success")
    failed = any(r["executed"] and r["status"] == "failed" for r in edits[:-1])
    return dict(
        cumulative=[int(passed and len(edits) <= i) for i in range(1, 4)],
        after_failure=int(passed and failed),
        after_rejection=int(passed and len(edits) > 1 and not failed),
    )


def analyze(scope, group, roots=None, recorded=None):
    data, _, hits = study.inputs(scope)
    batch = study.read(study.EV / scope / "frozen.json")
    old = study.prior.EV / study.POPULATIONS[scope]
    answer = study.read(old / "controls.json")
    tasks = {}
    by_choice = {"all": Counter(), "forced": Counter(), "multiple": Counter()}
    progress = {name: Counter() for name in study.ARMS}
    for row in group["rows"]:
        key = row["id"]
        entry = batch["records"][key]
        attempts = {name: arm["attempts"] for name, arm in entry["arms"].items()}
        plans = [r for r in attempts["causal"] if r["stage"] in causal_agent.PLANNING]
        cue = (
            reference(roots, data["tickets"][key], answer["tasks"][key], hits[key], entry)
            if roots
            else recorded["tasks"][key]["reference"]
        )
        focus = [r["plan"]["at"] if r["status"] == "diagnosed" else None for r in plans]
        require(
            cue["kind"] in KINDS
            and bool(cue["choices"]) == bool(plans)
            and (not plans or plans[0]["plan"]["at"] in cue["choices"]),
            "inconsistent diagnostic scope",
        )
        runs = {name: [r["at"] for r in rows if r["executed"]] for name, rows in attempts.items()}
        result = dict(focus=focus, runs=runs, reference=cue)
        tasks[key] = result
        flags = overlap(cue, result)
        by_choice["all"].update(flags)
        if cue["kind"] == "changed":
            by_choice["forced" if len(cue["choices"]) == 1 else "multiple"].update(flags)
        for name, events in attempts.items():
            edits = [r for r in events if r["stage"] not in causal_agent.PLANNING]
            stats = rounds(edits, row["arms"][name]["status"] == "passed")
            progress[name].update({str(i): k for i, k in enumerate(stats.pop("cumulative"), 1)})
            progress[name].update(stats)
    for name, stat in progress.items():
        same(stat["3"], group["summary"][name]["passed"])
        same(stat["after_failure"], group["summary"][name]["corrected_hidden"])
        same(stat["1"] + stat["after_failure"] + stat["after_rejection"], stat["3"])
    return dict(batch=study.fingerprint(batch), tasks=tasks, choice=by_choice, progress=progress)


def analysis(roots=None, recorded=None):
    # collect() first authenticates both seals and independently derived grades.
    cohorts = report.collect()
    return {
        scope: analyze(scope, group, roots, recorded[scope] if recorded else None)
        for scope, group in cohorts.items()
    }
