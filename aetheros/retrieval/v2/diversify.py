"""Frozen H′ (P) and early-stop (E) ablations over three complete ranked routes."""

from collections import Counter
from fractions import Fraction
import re
import unicodedata

from .rank import Ranker, _RRF, _span, fuse


def _terms(text):
    # Match corpus.words without mounting the host's annotation code in the ranker.
    return set(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def _jaccard(left, right):
    union = left | right
    return Fraction(len(left & right), len(union)) if union else Fraction(0)


def diversify(symbol, lexical, dense, *, early_stop=False):
    """Greedily rank by normalized RRF minus 1/5 of maximum prior word overlap."""
    routes = (symbol, lexical, dense)
    pool = fuse(*routes)  # Validate and deduplicate before summing route contributions.
    if not pool:
        return []

    scores = Counter()
    for route in routes:
        for ref, weight in zip(route, _RRF):
            scores[_span(ref)] += weight
    peak = max(scores.values())
    relevance = {span: score / peak for span, score in scores.items()}
    remaining = {_span(ref): ref for ref in pool}
    terms = {span: _terms(ref["text"]) for span, ref in remaining.items()}
    overlap = dict.fromkeys(remaining, Fraction(0))
    selected = []
    while remaining:
        best = min(remaining, key=lambda s: (overlap[s] / 5 - relevance[s], s))
        # Test the raw normalized fusion score in the *new* order. Never skip ahead.
        if early_stop and selected and relevance[best] < Fraction(1, 2):
            break
        selected.append(remaining.pop(best))
        for span in remaining:
            overlap[span] = max(overlap[span], _jaccard(terms[best], terms[span]))
    return selected


class AblationRanker(Ranker):
    """Preserve the original five routes and expose two independent rerankings."""

    def search(self, query: str, strategy: str) -> list[dict]:
        if type(strategy) is not str or strategy not in ("P", "E"):
            return super().search(query, strategy)
        search = super().search
        return diversify(search(query, "S"), search(query, "L"), search(query, "D"),
                         early_stop=strategy == "E")
