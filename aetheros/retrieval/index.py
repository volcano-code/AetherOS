"""Deterministic search over one host-selected, in-memory Python snapshot.

Each top-level statement is a document. No code is imported or executed.
Names match whole identifiers first, then distinct shared subtokens. Lexical
ranking uses BM25 (k1=1.2, b=0.75) on the cited lines, including comments.
All three strategies use ASCII words split at punctuation, underscores, case
boundaries and numbers. Only positive scores count, with path/line tie breaks.
"""

import ast
from collections import Counter
from hashlib import sha256
import json
import math
import re
from types import MappingProxyType
from typing import NamedTuple

_PATH = re.compile(r"src/([A-Za-z][A-Za-z0-9_]{0,63})\.py")
_WORD = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
_EXCLUDED = re.compile(
    r"private|credential|oracle|hidden|holdout|secret|password|token|api_?key|id_rsa",
    re.IGNORECASE,
)


def _tokens(text):
    return [word.lower() for word in _WORD.findall(text)]


def _validate(path, source):
    match = _PATH.fullmatch(path) if type(path) is str else None
    if (not match or _EXCLUDED.search(path)
            or {"test", "tests"}.intersection(_tokens(match[1]))):
        raise ValueError("excluded path")
    # AST line numbers and splitlines() must always refer to the same lines.
    if (type(source) is not str or not 1 <= len(source) <= 4096
            or len(source.encode()) > 4096
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x85\u2028\u2029]", source)):
        raise ValueError("invalid source")


def _symbols(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return (node.name,)
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        return tuple(n.id for n in ast.walk(node)
                     if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    return ()


class _Block(NamedTuple):
    path: str
    start: int
    end: int
    names: tuple[str, ...]
    words: Counter
    length: int


def _excerpt(lines, start, end):
    text = "\n".join(lines[start - 1:end])
    if len(text.encode()) > 1024:
        raise ValueError("citation too large")
    return text


def _blocks(path, lines):
    try:
        module = ast.parse("\n".join(lines))
    except (SyntaxError, ValueError, RecursionError):
        raise ValueError("invalid Python reference") from None
    previous = 0
    for node in module.body:
        decorators = getattr(node, "decorator_list", ())
        start = decorators[0].lineno if decorators else node.lineno
        if start <= previous:
            raise ValueError("multiple statements share a citation line")
        previous = node.end_lineno
        words = _tokens(_excerpt(lines, start, previous))
        yield _Block(path, start, previous, _symbols(node), Counter(words), len(words))


class Index:
    """The target contributes to revision identity but cannot be queried."""

    def __init__(self, files: dict[str, str], target: str):
        if (type(files) is not dict or not 1 <= len(files) <= 8
                or type(target) is not str or target not in files):
            raise ValueError("invalid snapshot")
        self._target = target
        snapshot = files.copy()
        for path, source in snapshot.items():
            _validate(path, source)
        canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        self._revision = sha256(canonical.encode()).hexdigest()
        self._lines = MappingProxyType({
            path: tuple(source.splitlines()) for path, source in snapshot.items() if path != target
        })
        self._blocks = tuple(block for p, lines in self._lines.items() for block in _blocks(p, lines))
        count = len(self._blocks)
        frequency = Counter(term for block in self._blocks for term in block.words)
        self._idf = {t: math.log1p((count - n + 0.5) / (n + 0.5)) for t, n in frequency.items()}
        self._average = sum(b.length for b in self._blocks) / (count or 1) or 1.0

    @property
    def target(self) -> str:
        return self._target

    @property
    def revision(self) -> str:
        return self._revision

    def read(self, path: str, start: int, end: int) -> dict:
        """Read an inclusive, 1-based range, preserving whitespace within lines."""
        if (type(path) is not str or path not in self._lines or type(start) is not int
                or type(end) is not int or not 1 <= start <= end <= len(self._lines[path])):
            raise ValueError("invalid reference")
        text = _excerpt(self._lines[path], start, end)
        return {"path": path, "start": start, "end": end, "revision": self.revision,
                "sha256": sha256(text.encode()).hexdigest(), "text": text}

    def _bm25(self, block, terms):
        saturation = 1.2 * (0.25 + 0.75 * block.length / self._average)
        return math.fsum(self._idf[t] * (2.2 * tf) / (tf + saturation)
                         for t in terms if (tf := block.words[t]))

    def search(self, query: str, strategy: str, k: int) -> list[dict]:
        if (type(query) is not str or len(query) > 512 or not query.strip()
                or len(query.encode()) > 512 or "\x00" in query
                or type(strategy) is not str or strategy not in ("path", "symbol", "lexical")
                or type(k) is not int or not 1 <= k <= 5):
            raise ValueError("invalid query")
        terms = sorted(set(_tokens(query)))
        identifiers = set(re.findall(r"[a-zA-Z][a-zA-Z0-9_]*", query.lower()))
        hits = []
        for block in self._blocks:
            if strategy == "lexical":
                score = self._bm25(block, terms)
            else:
                names = (block.path[4:-3],) if strategy == "path" else block.names
                exact = any(name.lower() in identifiers for name in names)
                overlap = set(_tokens(" ".join(names))).intersection(terms)
                score = (len(terms) + 1) * int(exact) + len(overlap)
            if score > 0:
                hits.append((-score, block.path, block.start, block.end))
        return [self.read(path, start, end) for _, path, start, end in sorted(hits)[:k]]
