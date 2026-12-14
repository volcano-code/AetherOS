"""Candidate ranking over one in-memory snapshot. Context packing is host-side."""

from collections import Counter
from collections.abc import Callable
from fractions import Fraction
import math

from ..index import Index


_DEPTH = 5
_RRF = tuple(Fraction(1, 60 + rank) for rank in range(1, _DEPTH + 1))
_FIELDS = {"path", "start", "end", "revision", "sha256", "text"}


def _span(ref):
    if (type(ref) is not dict or ref.keys() != _FIELDS
            or any(type(ref[k]) is not str for k in ("path", "revision", "sha256", "text"))
            or type(ref["start"]) is not int or type(ref["end"]) is not int
            or not 1 <= ref["start"] <= ref["end"]):
        raise ValueError("invalid citation")
    return ref["path"], ref["start"], ref["end"]


def fuse(*rankings: list[dict]) -> list[dict]:
    """Equal-weight reciprocal rank fusion. Exact sums keep ties independent of route order."""
    citations = {}
    scores = Counter()
    revision = None
    for ranking in rankings:
        if type(ranking) is not list or len(ranking) > _DEPTH:
            raise ValueError("invalid candidate ranking")
        seen = set()
        for ref, weight in zip(ranking, _RRF):
            span = _span(ref)
            if revision is None:
                revision = ref["revision"]
            if revision != ref["revision"]:
                raise ValueError("mixed snapshot revisions")
            if span in seen or citations.setdefault(span, ref) != ref:
                raise ValueError("duplicate or conflicting citation")
            seen.add(span)
            scores[span] += weight
    order = sorted(scores, key=lambda span: (-scores[span], span))
    return [citations[span].copy() for span in order]


def _normalize(batch, count, dimension=None):
    """Validate the whole batch and scale before computing each Euclidean norm."""
    if type(batch) is not list or len(batch) != count:
        raise ValueError("invalid embedding count")
    vectors = []
    for row in batch:
        if type(row) is not list or not row or (dimension is not None and len(row) != dimension):
            raise ValueError("invalid embedding dimension")
        dimension = len(row)
        try:
            if any(type(x) not in (int, float) or not math.isfinite(x) for x in row):
                raise ValueError("invalid embedding value")
        except OverflowError:
            raise ValueError("invalid embedding value") from None
        scale = max(map(abs, row))
        if not scale:
            raise ValueError("zero embedding")
        scaled = [x / scale for x in row]
        norm = math.hypot(*scaled)
        vectors.append(tuple(x / norm for x in scaled))
    return vectors


class Ranker:
    """Reuse v1 citations and optionally encode the same documents once for dense search."""

    def __init__(self, files: dict[str, str], target: str,
                 embed: Callable[[list[str]], list[list[float]]] | None = None):
        self._index = Index(files, target)
        self._embed = embed
        self._documents = []
        if embed is not None:
            spans = sorted((b.path, b.start, b.end) for b in self._index._blocks)
            if spans:
                texts = [self._index.read(*span)["text"] for span in spans]
                vectors = _normalize(embed(texts), len(spans))
                self._documents = list(zip(spans, vectors, strict=True))

    def _dense(self, query):
        if self._embed is None:
            raise ValueError("dense search requires an encoder")
        # D runs independently of Index.search, so enforce its query limits here too.
        if (type(query) is not str or len(query) > 512 or not query.strip()
                or len(query.encode()) > 512 or "\x00" in query):
            raise ValueError("invalid query")
        if not self._documents:
            return []
        dimension = len(self._documents[0][1])
        vector, = _normalize(self._embed([query]), 1, dimension)
        hits = []
        for span, document in self._documents:
            cosine = math.fsum(q * d for q, d in zip(vector, document, strict=True))
            hits.append((-cosine, span))
        return [self._index.read(*span) for _, span in sorted(hits)[:_DEPTH]]

    def search(self, query: str, strategy: str) -> list[dict]:
        """Return an entire top-five route or the full ordered union of fused routes."""
        if type(strategy) is not str or strategy not in ("S", "L", "F", "D", "H"):
            raise ValueError("invalid strategy")
        if strategy == "D":
            return self._dense(query)
        if strategy == "L":
            return self._index.search(query, "lexical", _DEPTH)
        symbol = self._index.search(query, "symbol", _DEPTH)
        if strategy == "S":
            return symbol
        lexical = self._index.search(query, "lexical", _DEPTH)
        if strategy == "F":
            return fuse(symbol, lexical)
        return fuse(symbol, lexical, self._dense(query))
