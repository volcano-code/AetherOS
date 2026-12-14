"""Judge an already sealed pair of rankings. No model invocation or per-case output."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.retrieval.v2.corpus import decode, require, VARIANTS  # noqa: E402
from aetheros.retrieval.v2.decision import decide  # noqa: E402
from aetheros.retrieval.v2.scoring import score, summarize  # noqa: E402
from aetheros.retrieval.v2.split import screen  # noqa: E402
from scripts import aetheros_retrieval_split as split  # noqa: E402
from scripts.ci.paired_worker import digest  # noqa: E402


def check_slots(ranked, candidate):
    require(type(candidate) is str and candidate in tuple("LFDHPE"))
    require(type(ranked) is list and len(ranked) == 24)
    for pair in ranked:
        require(type(pair) is dict and set(pair) == {"S", candidate})
        for slot in pair.values():
            require(type(slot) is dict and set(slot) == {"status", "candidates", "digest"})
            refs = slot["candidates"]
            require(type(refs) is list and slot["digest"] == digest(refs)
                    and slot["status"] in ("ok", "timeout", "error")
                    and (slot["status"] == "ok" or not refs))


def paired(families, ranked, candidate):
    """Validate citations from original source, including discarded ranks and failed slots."""
    check_slots(ranked, candidate)
    require(len(families) == 12)
    rows = {m: [] for m in ("S", candidate)}
    for i, family in enumerate(families):
        for j, variant in enumerate(VARIANTS):
            for m in rows:
                item = ranked[2*i+j][m]
                rows[m].append(score(family, variant, m, item["candidates"], status=item["status"]))
    delta = [a["recall"] - b["recall"] for a, b in zip(rows[candidate], rows["S"], strict=True)]
    gains = [delta[i] + delta[i + 1] for i in range(0, len(delta), 2)]
    pairs = {"wins": sum(g > 0 for g in gains), "ties": gains.count(0),
             "losses": sum(g < 0 for g in gains), "query_regressions": sum(d < 0 for d in delta)}
    return {"summary": {m: summarize(items) for m, items in rows.items()}, "pairs": pairs}


def _validate_counts(row):
    integer = {"families", "queries", "gold_count", "kept", "truncated", "context_bytes",
               "candidate_count", "top3_count", "empty_candidates", "empty", "timeout", "error"}
    ratios = {"mean_bytes"}
    prefixes = ("candidate_", "top3_", "")
    for prefix in prefixes:
        integer.update(prefix + k for k in ("full_families", "full_queries", "hits"))
        ratios.update(prefix + k for k in ("macro_recall", "precision"))
    require(set(row) == integer | ratios | {"strategy"}
            and all(type(row[k]) is int and row[k] >= 0 for k in integer))
    require(row["candidate_count"] <= 24 * 15 and row["top3_count"] <= 24 * 3
            and row["truncated"] + row["kept"] == row["top3_count"]
            and row["empty_candidates"] <= row["empty"])
    previous = (24 * 15, 30, 24, 12, 48)
    for prefix, count in zip(prefixes, ("candidate_count", "top3_count", "kept"), strict=True):
        n, hits = row[count], row[prefix + "hits"]
        full, both = row[prefix + "full_queries"], row[prefix + "full_families"]
        recall, precision = row[prefix + "macro_recall"], row[prefix + "precision"]
        require(type(recall) is float and 0 <= recall <= 1 and hits <= n
                and (precision is None if not n else type(precision) is float and precision == hits/n))
        ticks = round(48 * recall)
        partial = ticks - 2 * full
        dual_full = hits - full - partial
        require(2 * both <= full <= 12 + both and ticks / 48 == recall
                and 0 <= partial <= 24 - full and 0 <= dual_full <= 6 - partial
                and full - 18 <= dual_full <= full)
        current = (n, hits, full, both, ticks)
        require(all(a <= b for a, b in zip(current, previous, strict=True)))
        previous = current


def aggregate(stats, freeze, ranking_sha256, *, split_name):
    """Recompute the public decision from strictly aggregate fields only."""
    require(split_name in ("development", "holdout") and re.fullmatch("[0-9a-f]{64}", ranking_sha256))
    candidate, latency = freeze["candidate"], freeze["development_p95_us"]
    require(set(stats) == {"pairs", "summary"})
    summary, pairs = stats["summary"], stats["pairs"]
    decision = decide(summary, candidate, latency)
    for row in summary.values():
        _validate_counts(row)
    require(set(pairs) == {"wins", "ties", "losses", "query_regressions"}
            and all(type(n) is int and n >= 0 for n in pairs.values()))
    w, t, lost, drops = (pairs[k] for k in ("wins", "ties", "losses", "query_regressions"))
    delta = round(48 * (summary[candidate]["macro_recall"] - summary["S"]["macro_recall"]))
    require(w + t + lost == 12 and lost <= drops <= 2 * lost + t + w
            and w - 4 * lost <= delta <= 4 * w - lost)
    return {"version": 1, "split": split_name, "freeze_sha256": digest(freeze),
            "rankings_sha256": ranking_sha256, "candidate": candidate,
            "development_p95_us": latency, **stats, "decision": decision}


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _consume(job):
    """An interrupted scoring attempt stays consumed, just like an interrupted ranking."""
    private, frozen = Path(job["private_file"]), job["freeze"]
    folder = private.parent / ("paired-" + frozen["commitment"]["sha256"])
    require(private.resolve(strict=True) == private and folder.resolve(strict=True) == folder
            and Path(job["rankings"]) == folder / "rankings.json")
    opened = parse_protocol_json((folder / "opened.json").read_bytes())
    require(opened == {"freeze_sha256": digest(frozen)})
    with (folder / "scoring").open("xb") as stream:
        stream.write(job["rankings_sha256"].encode("ascii"))
        stream.flush()
        os.fchmod(stream.fileno(), 0o400)
        os.fsync(stream.fileno())
    sync_directory(folder)


def judge(job):
    """The host sends this request only after closing the complete ranking file."""
    freeze, private = job["freeze"], job["private_file"]
    candidate = freeze["candidate"]
    raw = Path(job["rankings"]).read_bytes()
    require(sha256(raw).hexdigest() == job["rankings_sha256"])
    saved = parse_protocol_json(raw)
    require(set(saved) == {"freeze_sha256", "rankings"} and saved["freeze_sha256"] == digest(freeze))
    check_slots(saved["rankings"], candidate)
    lock = split.check("check")["commitment"]
    require(lock == freeze["commitment"])
    families = decode(split._public(split.DEV), "development")
    if private is not None:
        _consume(job)
        sealed = split.read_private(Path(private))
        require(sha256(sealed).hexdigest() == lock["sha256"])
        held = decode(sealed, "holdout")
        screen(families, held)
        families = held
    stats = paired(families, saved["rankings"], candidate)
    return aggregate(stats, freeze, job["rankings_sha256"],
                     split_name="development" if private is None else "holdout")


if __name__ == "__main__":
    try:
        result = judge(parse_protocol_json(sys.stdin.buffer.read()))
        print(json.dumps(result, allow_nan=False))
    except Exception:
        raise SystemExit(1) from None
