"""Function-level search over host-selected parent bytes. Never execute repository code.

The baseline ranks whole functions with BM25. Hybrid search combines lexical,
character TF-IDF and symbol rankings, then scores structure and query coverage.
The sparse vector channel is not a neural encoder. A caller may explicitly inject
the existing isolated BGE-M3 encoder or its recorded vectors as a fourth channel.
"""

import ast
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import math
import re

from aetheros.retrieval.index import _tokens
from aetheros.retrieval.v2.rank import _normalize


MAX_BYTES = 1024
_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_STOP = set("a an and are as at be by can for from if in into is it of on or should the to when with".split())
# Small general programming vocabulary for structural matching only.
_ALIASES = {
    "lookup": "get", "retrieve": "get", "retrieved": "get", "read": "get",
    "write": "set", "store": "set", "assign": "set", "print": "echo",
    "boolean": "bool", "integer": "int", "string": "str", "switch": "flag",
    "switches": "flag", "directory": "dir", "environment": "env",
    "launch": "run", "launching": "run", "execute": "run",
}


def _terms(words):
    return {_ALIASES.get(t, t.removesuffix("s") if len(t) > 3 and not t.endswith(("ss", "us", "is")) else t)
            for t in words if t not in _STOP}


@dataclass
class _Function:
    cite: dict
    text: str
    words: Counter
    name: set
    attributes: set
    module: set
    override: bool
    delegates: bool


def _window(lines, fn, query):
    """Prefer intact functions, then contiguous executable lines over long docstrings."""
    begin, end = fn.lineno - 1, fn.end_lineno
    sizes = [len(line.encode()) + 1 for line in lines[begin:end]]
    if sum(sizes) <= MAX_BYTES + 1:
        return begin, end
    first = fn.body[0].lineno - 1
    if ast.get_docstring(fn) is not None and len(fn.body) > 1:
        first = fn.body[1].lineno - 1

    # A sliding window scores each line once. Prefer more code on equal overlap.
    weights = [len(query & _terms(_tokens(line))) for line in lines[begin:end]]
    left = first
    cost = score = 0
    best = None
    for right in range(first, end):
        cost += sizes[right - begin]
        score += weights[right - begin]
        while cost > MAX_BYTES + 1:
            cost -= sizes[left - begin]
            score -= weights[left - begin]
            left += 1
        if left <= right and lines[right].strip():
            key = score, right - left, -left
            if best is None or key > best[0]:
                best = key, (left, right + 1)
    return best[1] if best else None


def _functions(files, revision, query):
    for path in sorted(files):
        raw = files[path]
        if (not re.fullmatch(r"src/(?:[a-zA-Z_]\w*/)*[a-zA-Z_]\w*\.py", path, re.ASCII)
                or re.search(r"/tests?[/.]|/test_|oracle|holdout|private|secret|credential", path, re.I)
                or type(raw) is not bytes or len(raw) > 512 * 1024 or b"\r" in raw
                or not raw.endswith(b"\n")):
            raise ValueError("invalid parent module")
        source = raw.decode()
        lines = source.split("\n")
        tree = ast.parse(source)
        classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
        methods = {cls.name: {m.name for m in cls.body if isinstance(m, _FUNCTION)}
                   for cls in classes}
        for scope in [tree, *classes]:
            owner = "" if scope is tree else scope.name
            bases = set() if not owner else {b.id for b in scope.bases if isinstance(b, ast.Name)}
            for fn in scope.body:
                if not isinstance(fn, _FUNCTION):
                    continue
                if any((isinstance(d, ast.Name) and d.id == "overload")
                       or (isinstance(d, ast.Attribute) and d.attr == "overload")
                       for d in fn.decorator_list):
                    continue
                window = _window(lines, fn, query)
                if not window:
                    continue
                start, end = window
                snippet = "\n".join(lines[start:end])
                symbol = f"{owner}.{fn.name}" if owner else fn.name
                cite = dict(path=path, symbol=symbol, function_start=fn.lineno, start=start + 1,
                            end=end, sha256=sha256(snippet.encode()).hexdigest(), revision=revision)
                names = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
                calls = {n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                         for n in ast.walk(fn) if isinstance(n, ast.Call)
                         and isinstance(n.func, (ast.Name, ast.Attribute))}
                words = Counter(_tokens("\n".join(lines[fn.lineno-1:fn.end_lineno])))
                yield _Function(cite, symbol + "\n" + snippet, words, _terms(_tokens(symbol)),
                                _terms(_tokens(" ".join(names | calls))), _terms(_tokens(path[:-3])),
                                any(fn.name in methods.get(b, ()) for b in bases), fn.name in calls)


def _bm25(docs, terms):
    counts = Counter(t for d in docs for t in d.words)
    lengths = [d.words.total() for d in docs]
    mean = sum(lengths) / len(docs) or 1
    idf = {t: math.log((len(docs) + 1) / (counts[t] + 0.5)) for t in terms}
    scores = []
    for d, size in zip(docs, lengths, strict=True):
        saturation = 1.2 * (0.25 + 0.75 * size / mean)
        scores.append(math.fsum(idf[t] * 2.2 * tf / (saturation + tf)
                                for t in terms if (tf := d.words[t])))
    return scores


def _grams(text):
    return Counter(token[i:i + 3] for token in _tokens(text) if token not in _STOP
                   for i in range(len(token) - 2))


def _sparse(docs, query):
    rows = [_grams(d.text) for d in docs]
    freq = Counter(key for row in rows for key in row)

    def vector(row):
        weights = {g: (1 + math.log(n)) * (1 + math.log((1 + len(docs)) / (1 + freq[g])))
                   for g, n in row.items()}
        length = math.hypot(*weights.values()) or 1
        return {g: w / length for g, w in weights.items()}

    q = vector(_grams(query))
    return [math.fsum(q.get(g, 0) * w for g, w in vector(row).items()) for row in rows]


def _dense(docs, query, embed):
    query_vector, = _normalize(embed([query]), 1)
    scores = []
    for start in range(0, len(docs), 16):
        items = [d.text for d in docs[start:start + 16]]
        for vec in _normalize(embed(items), len(items), len(query_vector)):
            scores.append(math.sumprod(query_vector, vec))
    return scores


def _order(scores):
    return sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: (-scores[i], i))


def _rerank(docs, query, terms, bm25, embed):
    # Reciprocal-rank fusion bounds the influence of a single outlier score.
    # Preserve compounds split in prose and emphasize repeated concepts in a name.
    words = _tokens(query)
    compounds = {a + b for a, b in zip(words, words[1:]) if a not in _STOP and b not in _STOP}
    terms = terms | compounds
    frequency = Counter(t for w in words for t in _terms([w]))
    identifiers = set(re.findall(r"\w+(?:\.\w+)*", query.casefold()))
    grams = set(_grams(query))
    symbols = [3 * len(d.name & terms) + len(d.attributes & terms) + len(d.module & terms)
               for d in docs]
    routes = [bm25, _sparse(docs, query), symbols]
    if embed is not None:
        routes.append(_dense(docs, query, embed))
    pool = Counter()
    for scores in routes:
        for rank, pos in enumerate(_order(scores)[:24], 1):
            pool[pos] += 8 / (8 + rank)
    for i in pool:
        d = docs[i]
        covered = len(terms & _terms(d.words))
        name = d.cite["symbol"]
        exact = name.casefold() in identifiers
        fuzzy = len(grams & _grams(name).keys()) / max(1, len(grams))
        repeat = sum(min(2, frequency[t] - 1) for t in d.name & terms if frequency[t])
        call_match = d.delegates and bool(d.name & terms)
        compound = bool((d.module | d.name) & compounds)
        pool[i] += (1.2 * exact + 1.3 * fuzzy + 1.2 * compound
                    + 0.52 * repeat + 1.5 * call_match
                    + 0.48 * len(d.name & terms) + 0.16 * len(d.attributes & terms)
                    + 0.65 * len(d.module & terms) + 0.12 * covered
                    + 0.65 * (d.override and bool(d.name & terms)))
    return sorted(pool, key=lambda i: (-pool[i], i))


def search(files: dict[str, bytes], revision: str, query: str, *, hybrid: bool = True,
           k: int = 5, embed=None) -> list[dict]:
    """Return one evidence-bound citation per hit. A missing encoder never triggers a fetch."""
    if (type(files) is not dict or not 1 <= len(files) <= 32
            or any(type(p) is not str or len(p) > 256 for p in files)
            or type(revision) is not str or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision)
            or type(query) is not str or not query.strip() or len(query.encode()) > 2048
            or "\x00" in query or type(k) is not int or not 1 <= k <= 20
            or type(hybrid) is not bool or (embed is not None and (not hybrid or not callable(embed)))):
        raise ValueError("invalid function search")
    words = sorted(set(_tokens(query)) - _STOP)
    terms = _terms(words)
    docs = list(_functions(files, revision, terms))
    if not docs:
        return []
    lexical = _bm25(docs, words)
    ranked = _rerank(docs, query, terms, lexical, embed) if hybrid else _order(lexical)
    return [docs[i].cite for i in ranked[:k]]
