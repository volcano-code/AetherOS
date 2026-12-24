"""Probe a candidate and an optional direct dependency without importing the repository."""

import ast
from textwrap import indent

from . import call_search, coedit
from .public_trace import probe
from aetheros.history.fourteen_trace import failures


# Only type names and target-relative positions. Never return exception strings or locals.
HANDLER = """
except Exception as _observed:
    tb=_observed.__traceback__
    stack=[]
    while tb and len(stack)<6:
        frame=tb.tb_frame
        if frame.f_code.co_filename=='target':
            kinds={k:type(v).__name__[:40] for k,v in list(frame.f_locals.items())[:6] if not k.startswith('_')}
            stack.append([tb.tb_lineno,kinds])
        tb=tb.tb_next
    return {'__aetheros_observed__':[type(_observed).__name__,stack]}
"""


def spectrum(text, driver, rows):
    observed = probe(text, "try:\n" + indent(driver, "    ") + HANDLER, rows)
    for item in observed or ():
        kind, value = item["value"]
        if kind == "value" and isinstance(value, dict) and set(value) == {"__aetheros_observed__"}:
            error, stack = value["__aetheros_observed__"]
            item.update(value=["error", error], frames=stack)
    return observed


def bundle(repo, hit, changes):
    parts = {
        k: changes[k] if k in changes else coedit.source(repo, v) for k, v in hit["sites"].items()
    }
    program = parts["A"]
    if "B" in parts:
        actual = hit["sites"]["B"]["symbol"]
        name = hit["edge"]["name"]
        program += "\n" + parts["B"]
        if "." in name:
            obj, attr = name.split(".")
            program += f"\n{obj}=N({attr}={actual})"
        elif name != actual:
            program += f"\n{name}={actual}"
    return program


def options(repo, links, index):
    cite = repo.index[index][0]
    hit = dict(sites={"A": cite})
    for edge in links.get(index, []):
        peer = repo.index[edge["to"]][0]
        if "." in peer["symbol"] or peer["symbol"] == cite["symbol"].split(".")[-1]:
            continue
        if ast.parse(coedit.source(repo, peer)).body[0].__class__ is not ast.FunctionDef:
            continue
        hit["sites"]["B"] = peer
        hit["edge"] = edge
        break
    return hit


def locate(repo, ticket, encode, trace=spectrum):
    top, links, record = call_search.rank(repo, ticket.issue, encode)
    probes = []
    matches = []
    for index in top:
        try:
            hit = options(repo, links, index)
            cite = hit["sites"]["A"]
            fn = ast.parse(coedit.source(repo, cite)).body[0]
        except (SyntaxError, ValueError):
            continue
        if (
            not isinstance(fn, ast.FunctionDef)
            or fn.body[0].lineno == 1
            or (len(fn.body) == 1 and ast.get_docstring(fn) is not None)
        ):
            continue
        probes.append(hit)
        if not ticket.inputs:
            matches.append(len(probes) - 1)
            break
        if ticket.adapter == "return ENTRY(*x)":
            args = fn.args
            count = len(args.posonlyargs) + len(args.args)
            if "." in cite["symbol"] or any(
                len(x) < count - len(args.defaults) or (not args.vararg and len(x) > count)
                for x in ticket.inputs
            ):
                hit["skip"] = "signature"
                continue
        observations = trace(bundle(repo, hit, {}), ticket.driver(cite), ticket.inputs)
        if not observations:
            hit["skip"] = "no_trace"
            continue
        hit["observations"] = observations
        values = [r["value"] for r in observations]
        bad = failures(observations, ticket.expected)
        if not bad or (ticket.actual and values != ticket.actual):
            continue
        if all(v[0] == "error" for v in values):
            if not ticket.actual or any(not r.get("frames") for r in observations):
                continue
            matches.append(len(probes) - 1)
        elif ticket.actual or len(bad) < len(values):
            matches = [len(probes) - 1]
            break
        else:
            matches.append(len(probes) - 1)
    return dict(
        probes=probes,
        choice=matches[0] if len(matches) == 1 else None,
        ambiguous=len(matches) > 1,
        search=record,
    )
