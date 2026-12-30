"""Blind public reproduction, competing Python edits, and bounded execution."""

import ast
from collections import Counter
from copy import deepcopy
from math import log
import re

from scripts import aetheros_contrast as contrast
from aetheros.history.admit_runner import fingerprint
from aetheros.history.admission import require
from aetheros.workbench.local_repository import terms
from aetheros.workbench.coedit import source

base = contrast.base
prior = contrast.prior
VERSION = "R5-09.1"
LIMIT = 3
ARMS = ("rules", "model", "hybrid")


def rank(repo, ticket):
    """Weight rare terms, public adapter dependencies and public issue vocabulary."""

    def words(s):
        return terms(s) | set(re.findall(r"[a-z]{3,}", s.lower()))

    query = words(ticket.issue)
    deps = words(ticket.adapter) - words("global return ENTRY lambda import from")
    candidates = []
    for cite, *_ in repo.index:
        text = source(repo, cite)
        names = words(cite["symbol"])
        body = words(text)
        candidates.append((cite, names, body, words(cite["path"])))
    freq = Counter(w for _, names, body, path in candidates for w in names | body | path)

    def score(row):
        _, names, body, path = row

        def weight(w):
            return 1 + log((1 + len(candidates)) / (1 + freq[w]))

        return sum(
            weight(w)
            * ((5 if w in names else 0) + (1 if w in body else 0) + (0.3 if w in path else 0))
            for w in sorted(query)
        ) + sum(1.6 * weight(w) for w in sorted(deps & body))

    return [
        r[0] for r in sorted(candidates, key=lambda r: (-score(r), r[0]["path"], r[0]["start"]))[:8]
    ]


def locate(repo, ticket, trace):
    attempts = []
    for cite in rank(repo, ticket):
        obs = trace(source(repo, cite), ticket.driver(cite), ticket.inputs)
        match = base.search.previous._confirmed(obs, len(ticket.inputs)) and fingerprint(
            [x["value"] for x in obs]
        ) == fingerprint(ticket.actual)
        attempts.append(dict(cite=cite, match=match))
        if match:
            return attempts, dict(sites={"A": cite}, observations=obs)
    return attempts, None


def variants(profile, points):
    """Typed mutations of existing operands only. No expected outputs as literals."""
    boundary = {ast.Lt: ast.LtE, ast.Gt: ast.GtE, ast.LtE: ast.Lt, ast.GtE: ast.Gt}
    for at in points:
        stmt = profile.flow.nodes[at]
        expr = base.search.fragments.operand(stmt)
        for node in ast.walk(expr):
            if (
                isinstance(node, ast.Compare)
                and len(node.ops) == 1
                and type(node.ops[0]) in boundary
            ):
                new = boundary[type(node.ops[0])]()
                yield at, ast.unparse(deepcopy(expr, {id(node.ops[0]): new}))
        if isinstance(stmt, ast.Return) and isinstance(expr, (ast.Name, ast.Attribute, ast.Call)):
            yield at, "(" + ast.unparse(expr) + ") or None"
        if (
            isinstance(expr, ast.List)
            and len(expr.elts) == 1
            and not isinstance(expr.elts[0], ast.Starred)
        ):
            value = ast.unparse(expr.elts[0])
            yield at, f"[{value}] if {value} else []"
        if isinstance(stmt, ast.If) and isinstance(expr, (ast.Name, ast.Attribute)):
            yield at, ast.unparse(expr) + " is not None"


def rules(repo, ticket, hit, sources, profile, points):
    items = base.search.fragments.catalog(
        repo, hit["sites"], sources, profile, issue=ticket.issue, observations=hit["observations"]
    )
    offered = [(a.proposal, [a.public()]) for a in items]
    for at, expr in variants(profile, points):
        try:
            parts = [dict(at=at, expr=expr)]
            offered.append((base.compile_group(repo, hit, sources, profile, parts), parts))
        except prior.EditError:
            continue
    return offered


async def generate(repo, ticket, hit, info, ask):
    ticket = base.grounded_revision.ground(ticket, hit)
    sources, profile, points = base.analyze(repo, ticket, hit)
    options = {"rules": rules(repo, ticket, hit, sources, profile, points), "model": []}
    turns = []
    if ask and points:
        prompt = contrast.request(ticket, sources, points, info)
        prompt["system"] += (
            " The alternatives are run independently. Give different hypotheses, correct the smallest faulty operation. Keep all passing examples."
        )
        answer, error, turn = await ask(prompt)
        record = dict(turn=turn, error=error, answer=answer, rejected=[])
        turns.append(record)
        if answer:
            groups = [[answer[k]] for k in ("fix", "alternative", "guard")]
            if answer["mode"] == "pair":
                groups = [groups[0] + groups[1], groups[2]]
            for group in groups:
                try:
                    parts = [prior.normalize(v, points) for v in group]
                    p = base.compile_group(repo, hit, sources, profile, parts)
                    options["model"].append((p, parts))
                except prior.EditError as exc:
                    record["rejected"].append([exc.layer, exc.code])
    return options, turns


def candidates(options, arm):
    require(arm in ARMS, "unknown arm")
    seen = set()
    for i in range(max(map(len, options.values()))):
        for kind in ("rules", "model") if arm == "hybrid" else (arm,):
            if i >= len(options[kind]):
                continue
            p, parts = options[kind][i]
            key = base.search.fragments.identity(p)
            if key in seen:
                continue
            seen.add(key)
            yield kind, p, parts
            if len(seen) == LIMIT:
                return


def compete(repo, ticket, hit, options, arm, trace):
    attempts = []
    passing = []
    for kind, p, parts in candidates(options, arm):
        row = prior.attempt(repo, ticket, hit, p, parts, trace, attempts)
        row["origin"] = kind
        attempts.append(row)
        if not row["executed"]:
            return dict(attempts=attempts, choice=None), None
        if not row["error"]:
            lines = [
                line
                for line in p["diff"].splitlines()
                if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))
            ]
            cost = [len(p["modules"]), len(lines), sum(map(len, lines))]
            row["cost"] = cost
            passing.append((cost, len(attempts) - 1, p))
    _, idx, proposal = min(passing) if passing else (None, None, None)
    return dict(attempts=attempts, choice=idx), proposal


async def solve(repo, ticket, hit, ask, trace=prior.ctx.spectrum):
    info = contrast.prepare(repo, ticket, hit, trace)
    options, rows = await generate(repo, ticket, hit, info, ask)
    outcome, p = compete(repo, ticket, hit, options, "hybrid" if ask else "rules", trace)
    info.update(outcome)
    info["probes"] = [r for r in outcome["attempts"] if r["origin"] == "rules"]
    if rows:
        tried = [r for r in outcome["attempts"] if r["origin"] == "model"]
        rows[0].update(
            executed=any(r["executed"] for r in tried), selected=[r["selected"] for r in tried]
        )
    return rows, p, info
