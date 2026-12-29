"""Optional, evidence-gated recovery after exhausted expression edits.

Account for up to two isolated probes and at most one additional candidate.
Only use the public inputs. Never retry an inconclusive call or a public pass.
"""

import ast

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from . import (
    atomic_edit,
    causal_boundaries,
    causal_fragments,
    causal_interventions as probes,
    causal_operands as operands,
    causal_search as search,
    causal_translation,
    execution_context,
    reliable_agent,
)
from .edit_policy import check

INITIAL = "R5-03.5"
NUMERIC = "R5-03.5.1"
VERSION = "R5-03.5.2"
VERSIONS = (INITIAL, NUMERIC, VERSION)
OPERATIONS = ("premature_return", "numeric_default")


class _Candidate:
    """Do not promote a measurement to a patch, even when proposed by the model."""

    def __init__(self, facts):
        self.experiments = {f["syntax"] for f in facts}

    def compile_change(self, repo, sites, sources, profile, at, expr):
        patch = causal_fragments.compile_change(repo, sites, sources, profile, at, expr)
        check(causal_fragments.identity(patch) not in self.experiments, "policy", "diagnostic_only")
        stmt = profile.flow.nodes[at]
        if isinstance(stmt, ast.If):
            text = patch["edits"][-1]["new"]
            tree = ast.parse(text + "\n    pass" if text.endswith(":") else text)
            for n in ast.walk(tree):
                if isinstance(n, ast.BoolOp):
                    check(
                        not any(isinstance(x, ast.Constant) for x in n.values),
                        "policy",
                        "constant_guard",
                    )
        return patch


def render(repo, sites, row, edits):
    if row.get("kind") == "translate_error":
        return causal_translation.render(repo, sites, edits)
    if row.get("kind") in OPERATIONS:
        return atomic_edit.render(repo, sites, edits)
    return causal_boundaries.render(repo, sites, edits)


def _question(profile, ticket, sources, hit, prior, facts):
    notes = [
        "Temporary branch probes on original. Don't copy forced outcomes. Cases are zero-based."
    ]
    for item in facts:
        op = "invert" if item["force"] is None else "force " + str(item["force"])
        notes.append(
            f"{item['at']} {op} repaired={item['repaired']} regressed={item['regressed']} still_failing={item['failed']} new_errors={item['exceptions']}"
        )
    history = []
    for r in prior:
        state = dict(error=r["error"])
        if "at" in r:
            state["at"] = r["at"]
        if "feedback" in r:
            state.update(
                {
                    k: r["feedback"][k]
                    for k in ("repaired", "regressed", "counterexample")
                    if k in r["feedback"]
                }
            )
        history.append(state)
    req = search.request(profile, ticket, sources, dict(hit, grounding="\n".join(notes)), history)
    return dict(req, stage="correct")


def _option(options, prior):
    seen = {r["syntax"] for r in prior if "syntax" in r}
    for option in options:
        patch = option["proposal"]
        key = causal_fragments.identity(patch)
        if key in seen:
            continue
        return dict(
            stage="recover",
            origin="rule",
            turn=None,
            kind=option["kind"],
            at=option["at"],
            patch=fingerprint(patch["diff"]),
            syntax=key,
            executed=False,
            error=None,
            candidates=[],
            repairs=[],
            selected="option",
            route=None,
        ), patch
    return None, None


async def recover(repo, ticket, hit, prior, ask, *, trace, mode, version=VERSION):
    require(version in VERSIONS, "unknown investigation protocol")
    require(len(prior) <= search.EDITS and mode in search.MODES, "unexpected recovery context")
    info = dict(probes=[], exception=None)
    if any(r["status"] in ("inconclusive", "public_pass") for r in prior):
        return info, None, None
    sources = atomic_edit.sources(repo, hit["sites"])
    parent = hit["observations"]
    if search.causal_closure.focus(sources, parent):
        # The outer driver's line numbers are not those of the focused closure.
        return info, None, None
    exception = causal_translation.find(repo, ticket, hit)
    if exception:
        info["exception"] = {k: exception[k] for k in ("at", "source", "target")}
        options = [exception]
    else:
        facts, options = probes.inspect(repo, ticket, hit, trace, legacy=version == INITIAL)
        info["probes"] = facts
        if any(f["status"] != "measured" for f in facts):
            return info, None, None
    profile = search.Profile(sources, parent, ticket.expected, ticket.issue)
    evidence = info["probes"]
    focus = version == VERSION and not evidence and not exception
    if focus:
        options = operands.sequence_options(repo, hit, ticket, profile, sources)
    row, proposal = _option(options, prior)
    if not proposal:
        if mode == "rules":
            return info, None, None
        values = {}
        if focus and prior:
            values = operands.targets(profile, prior)
        if values:
            request = operands.request(profile, ticket, sources, hit, prior, values)
            info["operands"] = {
                k: dict(at=v.at, role=v.role, original=fingerprint(ast.dump(v.part)))
                for k, v in values.items()
            }
        elif any(f["repaired"] or f["regressed"] or f["exceptions"] for f in evidence):
            request = _question(profile, ticket, sources, hit, prior, evidence)
        else:
            return info, None, None
        row, answers = await search.base._ask(ask, request, None, [])
        row.update(stage="recover", origin="written", route=None, diagnostic=fingerprint(info))
        if answers:
            if values:
                row["operands"] = {k: item["at"] for k, item in answers.items()}
                answers = operands.expand(values, answers)
            proposal = search._select(
                repo, hit["sites"], sources, profile, answers, row, prior, _Candidate(evidence)
            )
        if not proposal:
            return info, row, None

    if len(proposal["edits"]) > 1:
        row["anchors"] = [e["at"] for e in proposal["edits"]]
    row.update(diagnostic=fingerprint(info), layer="execution")
    lens = search._lens(profile, row["at"])
    row.update(tool=lens, evidence=profile.inspect(row["at"], lens))
    program = execution_context.bundle(repo, hit, proposal["code"])
    require(all(fingerprint(program) != f["experiment"] for f in info["probes"]), "diagnostic only")
    result = trace(program, ticket.driver(hit["sites"]["A"]), ticket.inputs)
    if not reliable_agent._confirmed(result, len(parent)):
        row.update(status="inconclusive", error="incomplete_execution")
        return info, row, None
    error, feedback = reliable_agent._diagnose(ticket, parent, result, prior)
    row.update(
        executed=True,
        status="failed" if error else "public_pass",
        error=error,
        feedback=feedback,
        observed=result,
    )
    return info, row, proposal if not error else None


async def solve(repo, ticket, hit, ask, *, trace, mode, version=VERSION):
    rows, proposal = await search.solve(repo, ticket, hit, ask, trace=trace, mode=mode)
    info, row, extra = await recover(
        repo, ticket, hit, rows, ask, trace=trace, mode=mode, version=version
    )
    if row:
        rows.append(row)
    return rows, proposal or extra, info
