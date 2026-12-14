"""Validate shared snapshots, exhaustive annotations and both question budgets."""

import ast
from collections import Counter
import re
import unicodedata
import warnings

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.retrieval import benchmark
from aetheros.retrieval.index import Index


CATEGORIES = ("terminology", "distractor", "dual", "budget")
VARIANTS = ("original", "paraphrase")
FAMILIES = 12
MAX_DOCUMENT = 512 * 1024
_FIELDS = {"id", "rule", "category", "queries", "target", "files", "gold", "excluded"}


def require(ok):
    if not ok:
        raise ValueError("invalid retrieval split")


def words(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold()))


def _text(value, minimum):
    require(type(value) is str and value == value.strip() and value.isprintable()
            and minimum <= len(value.encode()) <= 512 and words(value))


def requests(family: dict) -> tuple[dict, ...]:
    """Project a validated family into two independent, label-free ranker inputs."""
    return tuple({"query": family["queries"][kind], "target": family["target"],
                  "files": family["files"].copy()} for kind in VARIANTS)


def _annotations(family, index):
    files, target = family["files"], family["target"]
    # v1 independently slices the original source by AST spans, not through Index.read.
    available = benchmark._blocks(files, target, index)
    require(len(available) >= 4 and {span[0] for span in available} == set(files) - {target})
    gold, excluded = [], []
    for key, result in (("gold", gold), ("excluded", excluded)):
        refs = family[key]
        require(type(refs) is list and refs)
        for ref in refs:
            require(type(ref) is dict and set(ref) == {"path", "start", "end", "why"})
            _text(ref["why"], 20)
            span = benchmark._span(ref)
            # Each statement must appear once, either required or excluded.
            require(span in available)
            citation = available.pop(span)
            require(index.read(*span) == citation)
            result.append(citation)
    size = 2 if family["category"] == "dual" else 1
    require(not available and len(gold) == len({r["path"] for r in gold}) == size)
    return gold, excluded


def profile(family: dict) -> dict:
    """Return public authoring diagnostics. Never export this for held-out data."""
    require(type(family) is dict and set(family) == _FIELDS)
    for field in ("id", "rule"):
        require(type(family[field]) is str and re.fullmatch("[a-z][a-z0-9_]{2,63}", family[field]))
    require(family["category"] in CATEGORIES and family["target"] == "src/solution.py")
    queries = family["queries"]
    require(type(queries) is dict and set(queries) == set(VARIANTS))
    for query in queries.values():
        _text(query, 40)
    require(words(queries["original"]) != words(queries["paraphrase"]))

    files, target = family["files"], family["target"]
    require(type(files) is dict and len(files) >= 4)
    index = Index(files, target)
    try:
        body = ast.parse(files[target]).body
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("invalid target") from exc
    require(len(body) == 1 and isinstance(body[0], (ast.FunctionDef, ast.AsyncFunctionDef)))
    gold, excluded = _annotations(family, index)
    contexts = {}
    for kind, request in zip(VARIANTS, requests(family), strict=True):
        require(request == {"query": queries[kind], "target": target, "files": files}
                and request["files"] is not files)
        base = {"issue": request["query"], "target": target, "source": files[target]}
        needed = benchmark._bytes(base, gold)
        require(needed <= benchmark.MAX_CONTEXT_BYTES)
        overflow = sum(benchmark._bytes(base, gold + [r]) > benchmark.MAX_CONTEXT_BYTES
                       for r in excluded)
        require(family["category"] != "budget" or overflow > 0)
        contexts[kind] = {"base_bytes": benchmark._bytes(base, []),
                          "gold_bytes": needed, "overflow_pairs": overflow}
    return {"id": family["id"], "category": family["category"], "revision": index.revision,
            "reference_files": len(files) - 1, "statements": len(gold) + len(excluded),
            "gold_count": len(gold), "contexts": contexts}


def decode(raw: bytes, split: str) -> list[dict]:
    """Decode one complete split. Cross-family screening is a separate host step."""
    require(0 < len(raw) <= MAX_DOCUMENT and split in ("development", "holdout"))
    data = parse_protocol_json(raw)
    require(type(data) is dict and set(data) == {"version", "split", "families"}
            and type(data["version"]) is int and data["version"] == 2 and data["split"] == split)
    families = data["families"]
    require(type(families) is list and len(families) == FAMILIES)
    with warnings.catch_warnings():
        warnings.simplefilter("error", SyntaxWarning)
        profiles = [profile(f) for f in families]
    require(Counter(p["category"] for p in profiles) == dict.fromkeys(CATEGORIES, 3))
    for key in ("id", "rule"):
        require(len({f[key] for f in families}) == FAMILIES)
    require(len({p["revision"] for p in profiles}) == FAMILIES)
    return families
