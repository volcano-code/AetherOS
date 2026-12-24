"""Static call resolution on a Git snapshot, then bounded dense reranking."""

import ast
from collections import defaultdict
from math import log
from textwrap import dedent

from aetheros.history import search_v3 as bge
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.ledger import canonical_json
from .guided import tokens


def module(path):
    return path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")


def aliases(tree, path):
    namespace = module(path).split(".")
    if not path.endswith("/__init__.py"):
        namespace.pop()
    result = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            if node.level > len(namespace):
                continue
            base = namespace[: len(namespace) + 1 - node.level] if node.level else []
            if node.module:
                base = [*base, node.module]
            for entry in node.names:
                result[entry.asname or entry.name] = ".".join([*base, entry.name])
        if isinstance(node, ast.Import):
            for entry in node.names:
                if entry.asname:
                    result[entry.asname] = entry.name
                else:
                    result[entry.name.split(".")[0]] = entry.name.split(".")[0]
    return result


def graph(repo):
    """Return possible edges. Skip ambiguous symbols, dynamic attributes and shadowed imports."""
    ids = defaultdict(set)
    for i, (c, *_) in enumerate(repo.index):
        qual = module(c["path"]) + "." + c["symbol"]
        ids[qual].add(i)
        ids[qual.removeprefix("src.")].add(i)
    by_file = defaultdict(dict)
    for i, (c, *_) in enumerate(repo.index):
        by_file[c["path"]][c["start"]] = i
    result = defaultdict(list)
    for path, positions in by_file.items():
        tree = ast.parse(repo.files[path].decode())
        imports = aliases(tree, path)
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef) or fn.lineno not in positions:
                continue
            i = positions[fn.lineno]
            local = {
                n.id
                for n in ast.walk(fn)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            }
            local.update(n.arg for n in ast.walk(fn) if isinstance(n, ast.arg))
            for node in ast.walk(fn):
                if not isinstance(node, ast.Call):
                    continue
                if isinstance(node.func, ast.Name):
                    name = node.func.id
                    if name in local:
                        continue
                    target = imports.get(name, module(path) + "." + name)
                elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    obj = node.func.value.id
                    name = obj + "." + node.func.attr
                    if obj in ("self", "cls") and "." in repo.index[i][0]["symbol"]:
                        target = (
                            module(path)
                            + "."
                            + repo.index[i][0]["symbol"].split(".")[0]
                            + "."
                            + node.func.attr
                        )
                    elif obj in imports and obj not in local:
                        target = imports[obj] + "." + node.func.attr
                    else:
                        continue
                else:
                    continue
                if len(ids.get(target, ())) != 1:
                    continue
                j = next(iter(ids[target]))
                if j != i:
                    result[i].append(dict(to=j, name=name, line=node.lineno))
    return dict(result)


def candidates(repo, issue, links):
    words = tokens(issue) - set(
        "should must would using only when use does will instead from have than after".split()
    )
    index = [(tokens(c["symbol"]), p, b) for c, _, p, b in repo.index]
    weights = {
        w: log(1 + len(index) / (1 + sum(w in n or w in p or w in b for n, p, b in index)))
        for w in words
    }
    scores = {}
    for i, (names, path, body) in enumerate(index):
        common = sorted(words & (names | path | body))
        if not common:
            continue
        value = sum(weights[w] * (3 if w in names else 1.6 if w in path else 1) for w in common)
        scores[i] = value * (1 + 0.21 * min(len(common), 6))
    order = sorted(scores, key=lambda i: (-scores[i], i))
    seeds = set(order[:10])
    related = set()
    for i, edges in links.items():
        for e in edges:
            if i in seeds:
                related.add(e["to"])
            if e["to"] in seeds:
                related.add(i)
    extra = sorted(related - set(order[:24]), key=lambda i: (-scores.get(i, 0), i))[:8]
    return order[:24] + extra, related


def rank(repo, issue, encode=bge._run):
    links = graph(repo)
    order, related = candidates(repo, issue, links)
    if not order:
        return [], links, {}
    docs = []
    for i in order:
        cite = repo.index[i][0]
        text = dedent(repo.excerpt(cite))
        docs.append(
            (cite["path"] + " " + cite["symbol"] + "\n" + text)
            .encode()[:720]
            .decode(errors="ignore")
        )
    payload = canonical_json([issue] + docs).encode()
    data = encode(payload)
    scores = data["cosines"]
    require(
        data["input_sha256"] == digest(payload)
        and len(scores) == len(order)
        and all(type(v) is int and abs(v) <= bge.worker.SCALE for v in scores),
        "encoder mismatch",
    )
    dense = sorted(range(len(scores)), key=lambda x: (-scores[x], x))

    def weight(x):
        return 1 / (6 + x) + 1 / (6 + dense.index(x)) + 0.02 * (order[x] in related)

    top = sorted(range(len(scores)), key=lambda x: (-weight(x), x))[:8]
    return [order[x] for x in top], links, dict(order=order, encoder=data, top=top)
