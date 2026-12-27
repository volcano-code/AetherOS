#!/usr/bin/env python3
"""Refresh (or check) the public data in the offline R4-21 report."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import (
    twentyone as study,
    twentyone_product as product,
    twentyone_review as review,
)  # noqa: E402

START = '<script type="application/json" id="dataset">'
END = "</script>"


require = study.require


def document_keys(cohort, rows):
    """Recompute document identity and reuse across parent commits, without running BGE."""
    seen = set()
    namespace = study.fingerprint(study.vectors.profile())
    for (key, repo, _), (name, row) in zip(cohort, rows.items(), strict=True):
        keys, documents = study.vectors.documents(repo, namespace)
        hits = len(seen.intersection(documents))
        require(
            key == name
            and len(keys) == row["functions"]
            and study.fingerprint(keys) == row["documents"]
            and hits == row["hits"]
            and len(documents) - hits == row["misses"],
            "parent documents or cache overlap changed",
        )
        seen.update(documents)
    return seen


def cache_digest(path, expected_keys=None):
    """Read the completed, private cache in key order. Never print keys or vectors."""
    require(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_uid == os.getuid()
        and not path.stat().st_mode & 0o077,
        "expected a private vector index",
    )
    h = sha256()
    count = 0
    previous = ""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "index integrity")
        for key, row, seal in db.execute("SELECT key, row, seal FROM vectors ORDER BY key"):
            require(
                isinstance(key, str)
                and re.fullmatch("[0-9a-f]{64}", key)
                and previous < key
                and isinstance(row, bytes)
                and len(row) == study.vectors.bge.FORMAT.size
                and sha256(key.encode() + row).hexdigest() == seal,
                "invalid cached embedding",
            )
            study.vectors._vector(row)
            previous = key
            if expected_keys is not None:
                require(key in expected_keys, "document absent from parent versions")
            count += 1
            h.update(bytes.fromhex(key + seal))
    require(count > 0, "empty cache")
    if expected_keys is not None:
        require(count == len(expected_keys), "incomplete cache")
    return dict(rows=count, ordered_key_seal_sha256=h.hexdigest())


def check_blocks(row, blocks, chunk):
    """The first batch contains the ephemeral query. It is evaluated last on a cold rebuild."""
    inputs = row["misses"] + 1
    offsets = [*range(chunk, inputs, chunk), 0]
    require(len(blocks) == row["batches"] == len(offsets), "incomplete block receipt")
    elapsed = 0
    for block, offset in zip(blocks, offsets, strict=True):
        require(
            set(block) == {"offset", "size", "duration_ns"}
            and all(type(v) is int for v in block.values())
            and block["offset"] == offset
            and block["size"] == min(chunk, inputs - offset)
            and block["duration_ns"] > 0,
            "incorrect block order, size or duration",
        )
        elapsed += block["duration_ns"]
    require(elapsed // 1_000_000 == row["elapsed_ms"], "index time differs")


def check_repeat(plan, frozen, data):
    """Bind a fresh preparation and both kinds of replay to the sealed requests."""
    batch = study.fingerprint(frozen)
    records = frozen["records"]
    require(
        data["batch"] == batch
        and list(data["cold"]) == plan["tasks"]
        and data["scope"] == "development_localization_independent_cache_rebuild"
        and type(data["paid_api_calls"]) is int
        and data["paid_api_calls"] == 0
        and type(data["live_wall_ms"]) is int
        and data["live_wall_ms"] > 0,
        "wrong repeat cohort or execution scope",
    )
    counts = {k: len(r["stream"]) for k, r in records.items()}
    for mode in ("recorded", "live"):
        expected = dict(
            batch=batch,
            mode=mode,
            probes=counts,
            tasks=len(records),
            arms=len(plan["routes"]),
            public=plan["public"],
            generation_calls=0,
        )
        require(study.fingerprint(data[mode]) == study.fingerprint(expected), "different replay")
    preparation = data["preparation"]
    require(
        preparation["execution"] == "document_blocks_then_query"
        and type(preparation["initial_rows"]) is int
        and preparation["initial_rows"] == 0
        and list(preparation["blocks"]) == plan["tasks"],
        "wrong cold run or task order",
    )
    total = hits = elapsed = 0
    for key, row in data["cold"].items():
        old = records[key]
        require(
            all(
                type(row[k]) is int and row[k] >= 0
                for k in ("hits", "misses", "functions", "batches", "elapsed_ms")
            )
            and row["elapsed_ms"] > 0
            and row["functions"] == old["functions"]
            and row["documents"] == old["index"]["documents"]
            and row["batches"] == 1 + row["misses"] // plan["index_profile"]["chunk"]
            and row["hits"] <= total
            and row["hits"] + row["misses"] == old["index"]["hits"]
            and not old["index"]["misses"],
            "unmatched cold preparation",
        )
        check_blocks(row, preparation["blocks"][key], plan["index_profile"]["chunk"])
        hits += row["hits"]
        total += row["misses"]
        elapsed += row["elapsed_ms"]
    cache = data["cache"]
    require(
        type(cache["rows"]) is int
        and cache["rows"] == total > 0
        and type(cache["ordered_key_seal_sha256"]) is str
        and re.fullmatch("[a-f0-9]{64}", cache["ordered_key_seal_sha256"])
        and type(data["wall_ms"]) is int
        and data["wall_ms"] >= elapsed,
        "invalid preparation receipt",
    )
    return dict(rows=total, hits=hits, duration_ms=elapsed, wall_ms=data["wall_ms"])


def check_products(native, browser, data):
    """Count each approved plan once, even when both sides ran or the first side stopped."""
    plans = (
        len(native["targeted"])
        + len(native["directories"])
        + len(native["without_click"])
        + sum(len(suites) for suites in native["humanize_files"].values())
    )
    expected = {
        "native": product.check_native(native),
        "workbench": product.check_browser(browser, native),
        "native_sources": dict(verified_snapshots=plans, execution=False),
    }
    require(
        study.fingerprint(expected) == study.fingerprint({k: data[k] for k in expected}),
        "product counts or trial scope differ",
    )


def public_data(directory):
    def read(name):
        return study.load(directory / (name + ".json"))

    plan, frozen, report = read("plan"), read("frozen"), read("report")
    review.check(plan, frozen, report)
    reference = read("reference")
    costs = study.check_reference(plan, reference)
    validation = read("validation")
    cache = check_repeat(plan, frozen, validation)
    native, browser = read("native"), read("workbench")
    check_products(native, browser, validation)
    legacy_records = study.load(study.GUIDED / "frozen.json")["records"]
    tasks = {}

    def cite(d):
        return dict(path=d["path"], symbol=d["symbol"], line=d["start"])

    for t in study.base.tasks():
        k = t["id"]
        raw = frozen["records"][k]
        arms = raw["arms"]
        options = {
            name: dict(top=v["top"], state=v["probes"], reason=v["reason"])
            for name, v in arms.items()
        }
        historical = legacy_records[k]["audit"]["location"]
        old = [
            dict(
                cite(p["sites"]["A"]),
                selected=i == historical["choice"],
                state=p.get("skip") or "observed",
            )
            for i, p in enumerate(historical["probes"])
        ]
        tasks[k] = dict(
            repo=t["repo"],
            legacy_ms=reference["rows"][k]["elapsed_ms"],
            size=raw["functions"],
            indexing={
                name: validation["cold"][k][name]
                for name in ("hits", "misses", "batches", "elapsed_ms")
            },
            arms=options,
            citations={i: cite(c) for i, c in raw["citations"].items()},
            legacy=old,
        )

    def compact(row):
        before = row["attempt"]["before"]
        return dict(
            status=row["status"],
            suite=row["plan"]["suite"],
            total=before.get("total"),
            failed=before.get("failed"),
            missing=before.get("missing"),
            tests=before.get("suite"),
            time_ms=before["duration_ms"] + row["attempt"].get("after", {}).get("duration_ms", 0),
            failures=before.get("failures", []),
            environment=row["plan"]["environment"],
        )

    repos = {}
    for key, c in product.CASES.items():
        folders = native["directories"][key]
        repos[key] = dict(
            repo=c.repository.name,
            issue=c.number,
            parent=c.parent.commit,
            reference=c.fixed.commit,
            focused=compact(native["targeted"][key]),
            directory=compact(folders),
            modules=[compact(row) for row in native["humanize_files"].get(key, {}).values()],
        )
    demo = browser["invoice"]
    return dict(
        cache=cache,
        report=report,
        tasks=tasks,
        reference=costs,
        repos=repos,
        trial=dict(
            diff=demo["diff"],
            tokens=demo["review"]["tokens"],
            calls=demo["review"]["mcp_calls"],
            counts=demo["review"]["decision"]["counts"],
            tests=demo["after"]["total"],
            before=demo["before"]["failed"],
            after=demo["after"]["failed"],
            patch=demo["review"]["decision"]["patch"],
            screens=len(browser["screenshots"]),
        ),
    )


def render(template, payload):
    require(template.count(START) == 1, "missing report dataset")
    head, _, body = template.partition(START)
    _, delimiter, footer = body.partition(END)
    require(delimiter, "unclosed report dataset")
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return head + START + data.replace("<", "\\u003c") + END + footer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, help="optional new file. Without it, check the published page"
    )
    parser.add_argument(
        "--cache",
        type=Path,
        action="append",
        default=[],
        help="verify a completed private index, repeat for each local copy",
    )
    parser.add_argument(
        "--roots",
        type=Path,
        nargs="+",
        help="rebuild document keys from the local parent revisions",
    )
    args = parser.parse_args()
    validation = study.load(study.EV / "validation.json")
    keys = None
    if args.roots:
        roots = {p.name.removesuffix(".git"): p for p in args.roots}
        expected = {t["repo"] for t in study.base.tasks()}
        require(set(roots) == expected and len(roots) == len(args.roots), "wrong parent roots")
        keys = document_keys(study.cohort(roots), validation["cold"])
    for path in args.cache:
        require(cache_digest(path, keys) == validation["cache"], "cache differs")
    text = (study.EV / "report.html").read_text(encoding="utf-8")
    data = public_data(study.EV)
    content = render(text, data)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            out.write(content)
    else:
        study.require(text == content, "offline report and published receipts differ")
    print(
        json.dumps(
            dict(
                batch=data["report"]["batch"],
                tasks=len(data["tasks"]),
                caches=len(args.cache),
                parent_documents=len(keys) if keys is not None else None,
            )
        )
    )


if __name__ == "__main__":
    main()
