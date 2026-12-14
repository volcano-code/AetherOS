"""Conservative family screening across the two v2 splits and prior public tasks."""

import ast
from dataclasses import dataclass
from difflib import SequenceMatcher
from itertools import combinations, product

from aetheros.evaluation.catalog import TASKS, development_metadata
from aetheros.evaluation.split import _structure
from aetheros.retrieval.benchmark import load_cases

from .corpus import words


@dataclass(frozen=True, repr=False)
class _Signature:
    names: frozenset[str]
    questions: tuple[tuple[str, ...], ...]
    shape: tuple[str, ...]
    references: frozenset[str]


def _signature(family):
    target, files = family["target"], family["files"]
    # Compare the whole read-only tree even when files have been renamed or reordered.
    refs = frozenset(ast.dump(ast.parse(text)) for p, text in files.items() if p != target)
    issues = family["queries"].values() if "queries" in family else (family["issue"],)
    return _Signature(frozenset((family["id"], family.get("rule", family["id"]))),
                      tuple(words(q) for q in issues), tuple(_structure(files[target])), refs)


def _legacy():
    for case in load_cases():
        yield _signature(case)
    for task in TASKS.values():
        yield _Signature(frozenset((task.slug, development_metadata(task)["family"])),
                         (words(task.issue),), tuple(_structure(task.before)), frozenset())


def _similar(a, b, threshold):
    # SequenceMatcher is order-sensitive. Neither ordering can waive a match.
    for left, right in ((a, b), (b, a)):
        matcher = SequenceMatcher(None, left, right, autojunk=False)
        if matcher.quick_ratio() >= threshold and matcher.ratio() >= threshold:
            return True
    return False


def _overlap(a, b):
    shared = len(a.references & b.references)
    smaller = min(len(a.references), len(b.references))
    if shared and (shared == smaller or (shared >= 2 and 3 * shared >= 2 * smaller)):
        return True
    if a.names & b.names or _similar(a.shape, b.shape, 0.92):
        return True
    for left, right in product(a.questions, b.questions):
        both, either = set(left) & set(right), set(left) | set(right)
        if len(both) >= 0.75 * len(either) or _similar(left, right, 0.85):
            return True
    return False


def screen(development: list[dict], holdout=()) -> None:
    """Reject collisions without disclosing which private family caused one.

    Inputs have already passed corpus.decode. Original public version pairs
    are compared with new families but deliberately not with one another.
    """
    current = [_signature(f) for f in (*development, *holdout)]
    legacy = tuple(_legacy())
    if (any(_overlap(a, b) for a, b in combinations(current, 2))
            or any(_overlap(a, b) for a, b in product(current, legacy))):
        raise ValueError("overlap in retrieval split")
