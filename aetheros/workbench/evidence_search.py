"""Independent candidate routes and bounded public probes on a single parent snapshot."""

import ast
from collections import Counter
import re
from textwrap import dedent
from time import monotonic_ns

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_trace import failures
from aetheros.ledger import canonical_json

from . import call_search, coedit, execution_context as ctx, repair_rules
from .autopilot import MAX_PROBES
from .vector_index import SCALE

DEPTH = 24
ROUTES = ("lexical", "graph", "dense", "merged", "structural", "full")


def _leaf(repo, i):
    return repo.index[i][0]["symbol"].split(".")[-1]


def _route(order, ranking):
    return dict(order=order, top=[order.index(i) for i in ranking[:MAX_PROBES]])


def top(route):
    return [route["order"][pos] for pos in route["top"]]


def _term_order(repo, issue, order, related):
    # Keep the term-cosine comparison on the original, short excerpts.
    docs = []
    for i in order:
        cite = repo.index[i][0]
        text = cite["path"] + " " + cite["symbol"] + "\n" + dedent(repo.excerpt(cite))
        docs.append(text.encode()[:720].decode(errors="ignore"))
    scores = repair_rules.lexical(canonical_json([issue, *docs]).encode())["cosines"]
    reranked = sorted(range(len(scores)), key=lambda x: (-scores[x], x))
    weight = {
        i: 1 / (6 + n) + 1 / (6 + reranked.index(n)) + 0.02 * (i in related)
        for n, i in enumerate(order)
    }
    return sorted(order, key=lambda i: -weight[i])


def _compound(repo, issue):
    """Match adjacent words to identifiers, including calls repeated in one function."""
    tokens = re.findall("[a-z0-9]+", issue.lower())
    phrases = {
        "_".join(window)
        for width in (2, 3)
        for i in range(len(tokens) - width + 1)
        if min(map(len, window := tokens[i : i + width])) >= 2 and len("_".join(window)) >= 7
    }
    matches = {i: phrases & (n | b) for i, (_, n, _, b) in enumerate(repo.index)}
    freq = Counter(w for words in matches.values() for w in words)
    boost = {}
    for i, words in matches.items():
        rare = {w for w in words if freq[w] <= DEPTH}
        if not rare:
            continue
        try:
            tree = ast.parse(coedit.source(repo, repo.index[i][0]))
        except (SyntaxError, RecursionError):
            continue
        calls = Counter(
            (node.func.id if isinstance(node.func, ast.Name) else node.func.attr).lower()
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute))
        )
        boost[i] = min(0.29, sum(0.095 + 0.17 * (calls[w] >= 2) for w in sorted(rare)))
    return boost


def _siblings(repo, order):
    """Reserve two slots for competing definitions of leading symbols, if necessary."""
    lead = order[:MAX_PROBES]
    if not lead:
        return order, order
    names = Counter(_leaf(repo, i) for i in range(len(repo.index)))
    reserved = set()
    peers = []
    for i in lead.copy():
        name = _leaf(repo, i)
        if i not in lead or names[name] not in (2, 3) or name in reserved:
            continue
        reserved.add(name)
        needed = [j for j in range(len(repo.index)) if _leaf(repo, j) == name and j not in lead]
        replaceable = [j for j in reversed(lead[4:]) if _leaf(repo, j) not in reserved]
        if len(peers) + len(needed) > 2 or len(needed) > MAX_PROBES - len(lead) + len(replaceable):
            continue
        for j in needed:
            if len(lead) == MAX_PROBES:
                lead.remove(replaceable.pop(0))
            lead.append(j)
            peers.append(j)
    return list(dict.fromkeys([*order, *peers])), lead


def _fuse(graph, related, dense, scores):
    merged = list(dict.fromkeys([*graph, *dense]))
    weights = Counter({i: 1 / (6 + k) for k, i in enumerate(graph)})
    # Equal similarities split the same rank. Nonpositive similarities carry no vote.
    for i in dense:
        if scores[i] > 0:
            weights[i] += 1 / (6 + sum(scores[j] > scores[i] for j in dense))
    for i in related.intersection(merged):
        weights[i] += 0.02
    return merged, weights


def _finish(repo, merged, weights, compounds):
    extra = sorted(compounds, key=lambda i: (-compounds[i], i))[:DEPTH]
    union = list(dict.fromkeys([*merged, *extra]))
    weights.update(compounds)
    full, ranking = _siblings(repo, sorted(union, key=lambda i: (-weights[i], i)))
    return _route(full, ranking)


def ranks(repo, issue, scores, *, elapsed=None):
    """Record shared component times in microseconds, excluding the separate BGE pass."""
    require(
        type(scores) is list
        and len(scores) == len(repo.index)
        and all(type(s) is int and abs(s) <= SCALE for s in scores),
        "invalid repository vector scores",
    )
    start = monotonic_ns()
    edges = call_search.graph(repo)
    linked = monotonic_ns()
    lexical, _ = call_search.candidates(repo, issue, {})
    routes = {"lexical": _route(lexical, _term_order(repo, issue, lexical, set()))}
    terms = monotonic_ns()
    graph, related = call_search.candidates(repo, issue, edges)
    seeded = monotonic_ns()
    routes["graph"] = _route(graph, _term_order(repo, issue, graph, related))
    reranked = monotonic_ns()
    dense = sorted(range(len(scores)), key=lambda i: (-scores[i], i))[:DEPTH]
    routes["dense"] = _route(dense, dense)
    sorted_dense = monotonic_ns()
    # Rank fusion cannot filter a dense hit solely because the text shares no terms.
    merged, weights = _fuse(graph, related, dense, scores)
    routes["merged"] = _route(merged, sorted(merged, key=lambda i: (-weights[i], i)))
    fused = monotonic_ns()
    compounds = _compound(repo, issue)
    expanded = monotonic_ns()
    routes["structural"] = _finish(repo, *_fuse(graph, related, [], []), compounds)
    structural = monotonic_ns()
    routes["full"] = _finish(repo, merged, weights, compounds)
    if elapsed is not None:
        # Public probes can follow a call even when an arm ignores edges during retrieval.
        common = linked - start
        seeds = common + seeded - terms
        fusion = seeds + fused - reranked
        elapsed.update(
            lexical=(terms - start) // 1000,
            graph=(common + reranked - terms) // 1000,
            dense=(common + sorted_dense - reranked) // 1000,
            merged=fusion // 1000,
            structural=(seeds + structural - fused) // 1000,
            full=(fusion + expanded - fused + monotonic_ns() - structural) // 1000,
        )
    return routes, edges


def _callable(repo, cite, fn, ticket):
    if (
        not isinstance(fn, ast.FunctionDef)
        or fn.body[0].lineno == 1
        or (len(fn.body) == 1 and ast.get_docstring(fn) is not None)
    ):
        return "unsupported"
    if not ticket.inputs or ticket.adapter != "return ENTRY(*x)":
        return None
    if "." in cite["symbol"]:
        # A stripped method can be called as a plain function only for @staticmethod.
        previous = repo.files[cite["path"]].decode().split("\n")[cite["start"] - 2]
        if previous.strip() != "@staticmethod":
            return "receiver"
    args = fn.args
    width = len(args.posonlyargs) + len(args.args)
    if None in args.kw_defaults or any(
        len(row) < width - len(args.defaults) or (not args.vararg and len(row) > width)
        for row in ticket.inputs
    ):
        return "signature"
    return None


def _probe(repo, ticket, edges, index, trace):
    cite = repo.index[index][0]
    try:
        hit = ctx.options(repo, edges, index)
        fn = ast.parse(coedit.source(repo, cite)).body[0]
    except (SyntaxError, ValueError, RecursionError):
        return dict(sites={"A": cite}, skip="unsupported")
    reason = _callable(repo, cite, fn, ticket)
    if reason:
        return dict(hit, skip=reason)
    if not ticket.inputs:
        return dict(hit, static=True)
    rows = trace(ctx.bundle(repo, hit, {}), ticket.driver(cite), ticket.inputs)
    if (
        type(rows) is not list
        or len(rows) != len(ticket.inputs)
        or any(
            type(row) is not dict
            or not row.get("events")
            or type(row.get("value")) is not list
            or len(row["value"]) != 2
            or row["value"][0] not in ("value", "error")
            for row in rows
        )
    ):
        return dict(hit, skip="no_trace")
    hit["observations"] = rows
    values = [r["value"] for r in rows]
    if ticket.actual and fingerprint(values) != fingerprint(ticket.actual):
        return dict(hit, reject="different_actual")
    if not failures(rows, ticket.expected):
        return dict(hit, reject="no_failure")
    if any(v[0] == "error" for v in values) and (
        not ticket.actual or any(not r.get("frames") for r in rows if r["value"][0] == "error")
    ):
        return dict(hit, reject="incompatible")
    return dict(hit, matched=True)


def _named(issue, symbol):
    return bool(re.search(r"(?<!\w)" + re.escape(symbol) + r"(?!\w)", issue))


def _corroboration(repo, issue, edges, candidates):
    named = set()
    for i in candidates:
        cite = repo.index[i][0]
        if _named(issue, cite["path"]) or ("." in cite["symbol"] and _named(issue, cite["symbol"])):
            named.add(i)
    counts = Counter(c["symbol"] for c, *_ in repo.index)
    callers = set()
    for caller, links in edges.items():
        symbol = repo.index[caller][0]["symbol"]
        if (
            counts[symbol] == 1
            and any(e["to"] in candidates for e in links)
            and _named(issue, symbol)
        ):
            callers.update(e["to"] for e in links if e["to"] in candidates)
    evidence = named | callers
    if len(evidence) == 1:
        return next(iter(evidence)), "caller" if callers else "qualified"
    return None, "ambiguous"


def inspect(repo, ticket, route, edges, trace=ctx.spectrum):
    """Only spend a probe on each of the first eight. Do not accept the first match."""
    ranked = top(route)
    require(
        len(set(ranked)) == len(ranked) <= MAX_PROBES
        and all(type(i) is int and 0 <= i < len(repo.index) for i in ranked),
        "invalid probe budget",
    )
    probes = [_probe(repo, ticket, edges, i, trace) for i in ranked]
    matches = [n for n, p in enumerate(probes) if p.get("matched") or p.get("static")]
    selected = None
    reason = "not_located"
    unseen = set()
    if matches:
        eligible = [ranked[n] for n in matches]
        if not ticket.inputs:
            eligible = [j for j in eligible if _leaf(repo, j) == _leaf(repo, eligible[0])]
        names = {_leaf(repo, j) for j in eligible}
        unseen = {j for j in range(len(repo.index)) if j not in ranked and _leaf(repo, j) in names}
        unknown = {
            ranked[n]
            for n, hit in enumerate(probes)
            if hit.get("skip") in ("no_trace", "unsupported", "receiver")
            and _leaf(repo, ranked[n]) in names
        }
        candidates = set(eligible) | unseen | unknown
        if len(candidates) == 1:
            selected = eligible[0]
            reason = "observed" if ticket.inputs else "static_only"
        else:
            selected, reason = _corroboration(repo, ticket.issue, edges, candidates)
            if selected not in eligible:
                selected, reason = None, "ambiguous"
            elif not ticket.inputs:
                reason = "static_only"
    return dict(
        probes=probes,
        matches=matches,
        choice=ranked.index(selected) if selected is not None else None,
        ambiguous=reason == "ambiguous",
        reason=reason,
        unseen_peers=len(unseen),
        search=route,
    )
