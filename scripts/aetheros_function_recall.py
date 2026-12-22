"""Measure function retrieval on R4-06 *development* cases, with no model or network.

These five public cases informed reranking weights. This measures recall of a
specific definition, not repair success, line-level coverage or holdout performance.
"""

import argparse
import ast
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import function_search, pair_agent, pair_protocol
from aetheros.history.admission import require
from aetheros.history.admit_runner import hashes
from aetheros.history.snapshot import digest

ROOT = pair_protocol.ROOT
PROTOCOL = "ca8ff619b45a3a895800c638dbc41487e302403736fab8ce22c316506d76c146"
# Host-side labels from the earlier failure review. Never sent to either search route.
EXPECTED = {
    "H1": ("natural_list", 12),
    "H2": ("naturalsize", 38),
    "D1": ("get", 137),
    "D2": ("run", 184),
    "C1": ("Option.get_default", 2891),
}
SOURCES = (
    "scripts/aetheros_function_recall.py",
    "aetheros/history/function_search.py",
    "aetheros/retrieval/index.py",
    "aetheros/retrieval/v2/rank.py",
    "aetheros/history/pair_agent.py",
    "aetheros/history/repository.py",
    "aetheros/history/admit_catalog.py",
)
ROUTES = {"bm25": False, "hybrid": True}
IDENTITY = ("path", "symbol", "function_start")
FIELDS = {*IDENTITY, "start", "end", "sha256", "revision"}


def definitions(files):
    """Build an independent map to check symbol and line attribution on both routes."""
    result = {}
    for path, data in files.items():
        root = ast.parse(data.decode())
        for scope in [root, *(n for n in root.body if isinstance(n, ast.ClassDef))]:
            prefix = "" if scope is root else scope.name + "."
            for node in scope.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    result[path, prefix + node.name, node.lineno] = node.end_lineno
    return result


def measure(task, refs, ends, expected):
    require(expected in ends and len(refs) <= 3, "unverified development label or depth")
    seen, ranked, rank = set(), [], None
    for i, ref in enumerate(refs, 1):
        require(type(ref) is dict and ref.keys() == FIELDS and
                all(type(ref[k]) is int for k in ("function_start", "start", "end")),
                "invalid retrieval citation")
        identity = tuple(ref[k] for k in IDENTITY)
        require(identity in ends and identity not in seen
                and 1 <= ref["function_start"] <= ref["start"] <= ref["end"] <= ends[identity],
                "duplicate or unbound function")
        seen.add(identity)
        snippet = pair_agent.excerpt(task, ref)
        require(0 < len(snippet.encode()) <= function_search.MAX_BYTES, "invalid context length")
        ranked.append(dict(rank=i, citation=ref))
        if identity == expected:
            rank = i
    return dict(expected_rank_at_3=rank, top3=ranked)


def summarize(rows):
    result = {}
    for route in ROUTES:
        ranks = [row["results"][route]["expected_rank_at_3"] for row in rows]
        hits = [r for r in ranks if r is not None]
        result[route] = dict(total=len(rows), top1=hits.count(1), top3=len(hits),
                             recall_at_1=hits.count(1) / len(rows), recall_at_3=len(hits) / len(rows))
    return result


def evaluate(repos):
    plan = pair_protocol.load_checked(ROOT / "docs/evidence/r4-06/protocol.json", PROTOCOL)
    require([s["case"] for s in plan["tasks"]] == list(EXPECTED), "unexpected development cases")
    rows = []
    for spec in plan["tasks"]:
        key = spec["case"]
        task = pair_agent.view(key, repos)
        query_sha = digest(task.issue.encode())
        require(query_sha == spec["issue_sha256"] and task.revision == spec["parent"]["commit"]
                and sorted(task.files) == sorted(spec["readable"]), "development input drift")
        refs = {name: function_search.search(task.files, task.revision, task.issue,
                                             hybrid=hybrid, k=3)
                for name, hybrid in ROUTES.items()}
        expected = (task.target, *EXPECTED[key])
        ends = definitions(task.files)
        rows.append(dict(case=key, repo=spec["repo"], parent=spec["parent"],
                         file_sha256=hashes(task.files), query_sha256=query_sha,
                         expected=dict(zip(IDENTITY, expected, strict=True)),
                         results={name: measure(task, hits, ends, expected)
                                  for name, hits in refs.items()}))
    return dict(version="R4-07B", dataset="R4-06 public development only", used_for_tuning=True,
                holdout=False, measures="function identity only", protocol_sha256=PROTOCOL,
                source_sha256=hashes({p: (ROOT / p).read_bytes() for p in SOURCES}),
                query="unchanged issue", k=3, max_bytes_per_excerpt=function_search.MAX_BYTES,
                hybrid="BM25 + character trigram TF-IDF + symbols, RRF and structural reranking",
                dense_encoder=None, model_calls=0, paid_calls=0,
                summary=summarize(rows), tasks=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repos", type=Path, required=True)
    print(json.dumps(evaluate(parser.parse_args().repos), indent=2, ensure_ascii=False, allow_nan=False))
