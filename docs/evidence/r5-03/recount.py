"""Recompute R5-03 pass counts from receipts, with only Python's standard library.

The two previously disclosed cohorts live in the adjacent r5-02 directory.
No project imports, model inference or execution of recorded code. For an actual
rerun of the tests use scripts/aetheros_causal.py replay --execute in the repo.
"""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COHORTS = {"primary": ("blind", 24), "extension": ("extension", 16)}
ARMS = ("direct", "causal")


def read(p):
    return json.loads(p.read_bytes())


def check(ok, field):
    if not ok:
        raise ValueError("recount mismatch: " + field)


def digest(v):
    text = json.dumps(v, allow_nan=False, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(text.encode()).hexdigest()


def check_turn(turn, policy, seen):
    tag = turn["sha256"]
    check(
        tag not in seen and tag == digest({k: v for k, v in turn.items() if k != "sha256"}),
        "model response",
    )
    seen.add(tag)
    usage = turn["usage"]
    tokens, generated = usage["total_tokens"], usage["completion_tokens"]
    ms = turn["elapsed_ms"]
    check(
        all(type(n) is int and n > 0 for n in (tokens, generated, usage["prompt_tokens"], ms))
        and tokens == generated + usage["prompt_tokens"] <= policy["options"]["num_ctx"]
        and generated <= policy["options"]["num_predict"],
        "token or latency",
    )
    check(turn["model"] == policy["model"]["pin"] and turn["version"] == policy["runtime"], "model")
    return tokens, generated, ms


def complete(obs, n):
    return (
        type(obs) is list
        and len(obs) == n
        and all(
            type(r["events"]) is list
            and 0 < len(r["events"]) < 256
            and all(
                len(e) == 3
                and type(e[0]) is int
                and e[0] > 0
                and e[1] in ("line", "return", "exception")
                and type(e[2]) is str
                for e in r["events"]
            )
            and type(r["value"]) is list
            and len(r["value"]) == 2
            and r["value"][0] in ("value", "error")
            for r in obs
        )
    )


def trials(name, arm, ticket, policy, calls, seen):
    stats = Counter(tasks=1, contacted=int(bool(arm["attempts"])))
    next_plan = "diagnose" if name == "causal" else None
    failed = passed = stopped = False
    turns = arm["attempts"]
    for row in turns:
        check(not stopped, "early stop")
        tokens, output, ms = check_turn(row["turn"], policy, seen)
        stats.update(requests=1, tokens=tokens, completion=output, model_ms=ms)
        if next_plan:
            check(
                row["stage"] == next_plan
                and row["executed"] is False
                and not row.get("patch")
                and row["status"] in ("diagnosed", "fallback"),
                "diagnosis counted as attempt",
            )
            stats.update(
                diagnostics=1,
                diagnostic_tokens=tokens,
                diagnostic_ms=ms,
                fallbacks=int(row["status"] == "fallback"),
                reconsidered=int(next_plan == "reconsider"),
            )
            next_plan = None
            continue
        check(row["stage"] == ("correct" if stats["edits"] else "edit"), "edit order")
        stats["edits"] += 1
        if not row.get("patch"):
            check(row["executed"] is False and row["status"] == "rejected", "rejection")
            continue
        trace = next(calls, None)
        check(trace is not None, "missing trace")
        obs = trace["observed"]
        check(complete(obs, len(ticket["inputs"])) is row["executed"], "incomplete trace")
        if not row["executed"]:
            check(row["status"] == "inconclusive", "unconfirmed run")
            stopped = True
            continue
        check(digest(obs) == digest(row["observed"]), "different public result")
        stats["executions"] += 1
        passed = digest([r["value"] for r in obs]) == digest(ticket["expected"])
        check(row["status"] == ("public_pass" if passed else "failed"), "public result")
        stopped = passed
        if not passed:
            failed = True
            if stats["diagnostics"] == 1:
                next_plan = "reconsider"
    check(
        (not turns or stats["edits"] == policy["edits"] or stopped)
        and stats["edits"] <= policy["edits"]
        and stats["diagnostics"] <= policy["diagnostic_calls"][name]
        and (not turns or turns[-1]["stage"] in ("edit", "correct")),
        "budget",
    )
    check(bool(arm["program"]) == passed, "submission")
    stats.update(
        coverage=int(bool(stats["executions"])),
        public=int(passed),
        corrected_public=int(passed and failed),
    )
    return stats


def partition(t, ctrl):
    check(
        ctrl["public"] == list(range(4))
        and ctrl["hidden"] == list(range(4, len(ctrl["rows"])))
        and len({digest(x) for x in ctrl["rows"]}) == len(ctrl["rows"]) == len(ctrl["after"])
        and digest(ctrl["rows"][:4]) == digest(t["inputs"])
        and digest(ctrl["after"][:4]) == digest(t["expected"])
        and digest(ctrl["before"][:4]) == digest(t["actual"])
        and digest(ctrl["mutated"][:4]) == digest(t["expected"])
        and digest(ctrl["mutated"][4:]) != digest(ctrl["after"][4:]),
        "public/holdout separation",
    )


def held(values, ctrl):
    wanted = [ctrl["after"][i] for i in ctrl["hidden"]]
    check(wanted and type(values) is list and len(wanted) == len(values), "incomplete holdout")
    return digest(wanted) == digest(values)


def upstream(groups, name):
    # A shared selector must reproduce a failure. All selected tests must be comparable and pass.
    reproduced = False
    for group in groups.values():
        parent, reference, candidate = rows = [group[k] for k in ("parent", "reference", name)]
        if any(r["status"] != "completed" for r in rows):
            return False
        check(
            all(
                r["total"] > 0 and r["skipped"] == 0 and 0 <= r["failed"] <= r["total"]
                for r in rows
            ),
            "native count",
        )
        for key in ("suite", "environment", "pytest", "total", "image", "backend"):
            if len({r[key] for r in rows}) != 1:
                return False
        if reference["failed"] or candidate["failed"]:
            return False
        reproduced |= bool(parent["failed"])
    return reproduced


def compare(m, summary):
    for key in (
        "tasks",
        "contacted",
        "requests",
        "edits",
        "executions",
        "coverage",
        "tokens",
        "completion",
        "model_ms",
        "public",
        "passed",
        "corrected_public",
        "corrected_hidden",
        "fallbacks",
        "reconsidered",
    ):
        check(type(summary[key]) is int and summary[key] == m[key], key)
    for field, key in (
        ("requests", "diagnostics"),
        ("tokens", "diagnostic_tokens"),
        ("model_ms", "diagnostic_ms"),
    ):
        check(m[key] == summary["diagnostics"][field], key)


def recount(scope, folder=ROOT):
    old, count = COHORTS[scope]
    previous = folder.parent / "r5-02" / old
    path = folder / scope
    policy = read(folder / "policy.json")
    plan, hits, batch, report, native = (
        read(path / (f + ".json")) for f in ("plan", "locations", "frozen", "report", "native")
    )
    data, answer, legacy, prior = (
        read(previous / (f + ".json")) for f in ("public", "controls", "frozen", "report")
    )
    check(digest(policy) == plan["policy"] and scope == plan["scope"] == report["scope"], "policy")
    check(
        digest(data) == plan["public"] and digest(answer) == data["commitment"], "task commitment"
    )
    check(
        digest(hits) == plan["hits"]
        and digest(plan) == batch["registration"]
        and digest(batch["records"]) == batch["seal"]
        and digest(batch) == report["batch"] == native["batch"],
        "seal",
    )
    check(digest(legacy) == prior["batch"], "previous cohort")
    ids = [f"F{i:02}" for i in range(1, count + 1)]
    check(
        plan["tasks"] == ids
        and all(
            list(rows) == ids
            for rows in (
                batch["records"],
                hits,
                data["tickets"],
                answer["controls"],
                answer["tasks"],
                report["tasks"],
                native["tasks"],
            )
        ),
        "population",
    )
    totals = {name: Counter() for name in ARMS}
    pairs = {
        name: {g: [] for g in ("both", "causal_only", "comparison_only", "neither")}
        for name in ("direct", "reliable")
    }
    seen = set()
    obs = {}
    submitted = []
    for i, k in enumerate(ids):
        t = data["tickets"][k]
        ctrl = answer["controls"][k]
        task = answer["tasks"][k]
        entry = batch["records"][k]
        row = report["tasks"][k]
        chosen = legacy["records"][k]["location"]
        old_hit = chosen["probes"][chosen["choice"]] if chosen["choice"] is not None else None
        check(
            digest(old_hit) == digest(hits[k]) == entry["hit"]
            and digest(t) == entry["ticket"]
            and task["parent"] == t["parent"]
            and k == task["id"] == entry["key"],
            "case",
        )
        site = hits[k]["sites"]["A"] if hits[k] else None
        located = bool(
            site
            and site["path"] == task["path"]
            and site["revision"] == task["parent"]
            and site["start"] == task["lines"][0]
            and site["symbol"].split(".")[-1] == task["symbol"]
        )
        check(row["located"] is located, "location")
        partition(t, ctrl)
        check(
            list(entry["arms"]) == plan["order"][k] == list(ARMS)[:: (-1 if i % 2 else 1)],
            "paired order",
        )
        calls = iter(entry["calls"])
        previous_arm = legacy["records"][k]["arms"]["reliable"]
        winners = {
            "reliable": bool(
                located
                and previous_arm["program"]
                and held(prior["observations"][k]["reliable"], ctrl)
            )
        }
        check(
            winners["reliable"] == (row["arms"]["reliable"]["status"] == "passed"),
            "previous verdict",
        )
        for name, arm in entry["arms"].items():
            m = trials(name, arm, t, policy, calls, seen)
            check(bool(arm["attempts"]) == bool(hits[k]), "coverage")
            if m["public"] and k not in submitted:
                submitted.append(k)
            if m["public"] and located:
                values = report["observations"][k][name]
                obs.setdefault(k, {})[name] = values
                m["passed"] = int(held(values, ctrl))
            new_pass = bool(m["passed"])
            winners[name] = new_pass
            m["corrected_hidden"] = int(new_pass and m["corrected_public"])
            m["upstream"] = int(
                bool(m["public"]) and upstream(native["results"][k]["groups"], name)
            )
            check((native["tasks"][k][name] == "passed") == bool(m["upstream"]), "upstream")
            reported = row["arms"][name]
            check(
                new_pass == (reported["status"] == "passed")
                and reported["public"] is bool(m["public"])
                and all(
                    m[f] == reported[f]
                    for f in (
                        "requests",
                        "diagnostics",
                        "edits",
                        "executions",
                        "tokens",
                        "model_ms",
                    )
                ),
                "reported case",
            )
            totals[name].update(m)
        check(next(calls, None) is None, "extra trace")
        for name, groups in pairs.items():
            a, b = winners["causal"], winners[name]
            groups[
                "both" if a and b else "causal_only" if a else "comparison_only" if b else "neither"
            ].append(k)
    check(
        digest(pairs) == digest(report["paired"]) and digest(obs) == digest(report["observations"]),
        "paired grades",
    )
    check(list(native["results"]) == submitted, "native inputs")
    for name, m in totals.items():
        compare(m, report["totals"][name])
        check(
            native["totals"][name]
            == dict(tasks=count, passed=m["upstream"], submitted=m["public"]),
            "native totals",
        )
    return totals


if __name__ == "__main__":
    for scope in COHORTS:
        for name, m in recount(scope).items():
            print(
                scope,
                name,
                f"{m['passed']}/{m['tasks']} held, {m['public']} public, "
                f"{m['executions']}/{m['edits']} edits, {m['diagnostics']} diagnostic calls, "
                f"{m['upstream']} upstream, {m['tokens']} tokens, {m['model_ms']} ms",
            )
