"""Portable R4 candidate. Validate the extracted files and recount published decisions.

No network, imports from the checkout, model, Git, Docker or original code required.
This is an arithmetic replay, not a fresh run of either agent or judge.
"""

from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import re
from statistics import median

VERSION = "R4.26.0-rc1"
ASSETS = (
    "README.md",
    "index.html",
    "evidence.json",
    "replay.py",
    "APPLICATION.md",
    "AGENT.md",
    "INTERVIEW.md",
    "LICENSE",
    "CREDITS.md",
    "HUMANIZE-LICENSE.txt",
)


def check(value):
    if not value:
        raise ValueError("candidate evidence mismatch")


def integrity(manifest, files):
    check(manifest["version"] == VERSION and re.fullmatch("[0-9a-f]{40}", manifest["source"]))
    check(set(files) == set(ASSETS))
    check(manifest["sha256"] == {name: sha256(body).hexdigest() for name, body in files.items()})


def controlled(data, prefix, count):
    rows = data["rows"]
    check([r["id"] for r in rows] == [f"{prefix}{i + 1:02d}" for i in range(count)])
    for r in rows:
        check(len(r["wins"]) == 3 and all(type(k) is bool for k in r["wins"]))
        calls = [t for t in r["trace"] if t["origin"] == "model"]
        check(len(calls) <= 4 and sum(t["tokens"] for t in calls) == r["tokens"])
        check(sum(t["elapsed_ms"] for t in calls) == r["ms"])
        check(not r["wins"][2] or r["submitted"] and r["located"])
        check(
            not r["recovered"]
            or (
                r["wins"][2]
                and r["source"] == "model"
                and any(t["execution"] == "public_fail" for t in calls)
                and calls[-1]["execution"] == "public_pass"
            )
        )
    check(data["wins"] == [sum(r["wins"][i] for r in rows) for i in range(3)])
    check(
        data["pairs"]
        == [
            sum(r["wins"][1:] == pair for r in rows)
            for pair in [[True, True], [False, True], [True, False], [False, False]]
        ]
    )
    check(data["net"] == data["pairs"][1] - data["pairs"][2])
    check(
        data["only_model"]
        == sum(r["source"] == "model" and r["wins"][1:] == [False, True] for r in rows)
    )
    solved = [r for r in rows if r["wins"][2]]
    check(data["rules"] == sum(r["source"] == "grammar" for r in solved))
    check(data["constrained"] == sum(r["source"] == "model" and r["constrained"] for r in solved))
    check(data["free"] == sum(r["source"] == "model" and not r["constrained"] for r in solved))
    check(data["free"] + data["constrained"] + data["rules"] == len(solved))
    check(data["public"] == sum(r["submitted"] for r in rows))
    for name in ("ms", "tokens", "recovered", "located"):
        check(data[name] == sum(r[name] for r in rows))
    calls = [t for r in rows for t in r["trace"] if t["origin"] == "model"]
    check(len(calls) == data["requests"])
    edits = [t for t in calls if t["stage"] != "diagnose"]
    check(
        len(edits) == data["edits"]
        and data["executions"] == sum(e["execution"] != "static_reject" for e in edits)
    )
    return len(solved)


def reference_counts(blind):
    """Recount the editor diagnostic separately from actual candidate outcomes."""
    counts = dict(outside_search=0, validator_refused=0, accepted=0)
    for row in blind["rows"]:
        ref = row["reference"]
        check(set(ref) == {"result", "errors"} and ref["result"] in counts)
        errors = ref["errors"]
        check(type(errors) is list and bool(errors) == (ref["result"] == "validator_refused"))
        check(set(errors) <= {"signature_mismatch", "protected_effect", "new_call"})
        counts[ref["result"]] += 1
    check(counts == blind["diagnosis"] and sum(counts.values()) == 24)
    return counts


def check_times(timing, rows):
    check(set(timing) == {"cold", "documents", "memory"} and len(rows) == 12)
    for mode in timing.values():
        wall = mode["wall"]
        check(len(wall) == len(rows) and all(type(ms) is int and ms > 0 for ms in wall))
        for metric, submitted, estimate in [
            ("elapsed", False, False),
            ("estimated", False, True),
            ("review", True, False),
            ("review_estimated", True, True),
        ]:
            values = sorted(
                ms + (r["ms"] if estimate else 0)
                for ms, r in zip(wall, rows, strict=True)
                if not submitted or r["submitted"]
            )
            check(len(values) == (10 if submitted else 12))
            check(
                mode[metric]
                == {
                    "p50": median(values),
                    "p95": values[ceil(0.95 * len(values)) - 1],
                    "total": sum(values),
                }
            )
    return len(timing) * len(rows)


def check_native_times(events, row):
    path = (
        [("deliver", "review"), ("test", "failed"), ("revise", "invalid")]
        if row["revised"]
        else [("deliver", "invalid")]
    )
    check([(e["action"], e["outcome"]) for e in events] == path)
    check(sum(e["elapsed_ms"] for e in events) <= round(row["seconds"] * 1000))
    for event in events:
        steps = event["stages"]
        check(steps and steps[0]["name"] == "queue")
        check(type(event["waiting_ms"]) is int and event["waiting_ms"] >= 0)
        check(all(type(s["elapsed_ms"]) is int and s["elapsed_ms"] >= 0 for s in steps))
        # Stage durations and complete action time are truncated separately.
        check(0 <= event["elapsed_ms"] - sum(s["elapsed_ms"] for s in steps) <= len(steps))


def recount(data):
    e = controlled(data["development"], "E", 12)
    f = controlled(data["blind"], "F", 24)
    cards = data["practice"]
    check([c["key"] for c in cards] == ["A1", "A2", "B1", "B2"])
    check(
        all(
            0 < c["elapsed_ms"]
            and c["on_time"] is (c["elapsed_ms"] <= 90000)
            and c["tokens"] > 0
            and c["answer"]
            and c["lesson"]
            for c in cards
        )
    )
    native = data["native"]
    rows, metrics = native["rows"], native["metrics"]
    check([r["id"] for r in rows] == [f"N{i + 1:02d}" for i in range(6)])
    for r in rows:
        check_native_times(r["timeline"], r)
        stages = r["stages"]
        check(len(stages) == 7 and all(type(v) is bool for v in stages))
        check(stages == sorted(stages, reverse=True) and stages[5] == bool(r["digest"]))
    for i, k in enumerate(
        ("reproduced", "proposed", "tested", "passed", "accepted", "exported", "rehearsed")
    ):
        check(metrics[k] == sum(r["stages"][i] for r in rows))
    check(
        metrics["tasks"] == 6
        and metrics["delivery_repos"] == len({r["repo"] for r in rows if r["stages"][-1]})
    )
    for key in ("requests", "tokens", "revised"):
        check(metrics[key] == sum(r[key] for r in rows))
    check(metrics["model_ms"] == sum(r["ms"] for r in rows))
    check(metrics["goal_met"] is (metrics["rehearsed"] >= 3 and metrics["delivery_repos"] >= 2))
    wrong, right = data["challenge"]
    check(
        wrong["public"]["after"] == right["public"]["after"] == right["independent"]["after"] == 0
    )
    check(
        wrong["independent"]["after"] == 1
        and not wrong["digest"]
        and right["digest"]
        and right["restored"]
    )
    check(data["trial"]["status"] == "pending" and data["trial"]["goal_met"] is None)
    check(
        data["trial"]["scope"] == "public"
        and data["trial"]["review"]["wrong_approval_rate"] is None
    )
    check(data["trial"]["workbench"]["unassisted_rate"] is None)
    check(
        data["trial"]["review"]["participants"] == data["trial"]["workbench"]["participants"] == 0
    )
    return {
        "development": f"{e}/12",
        "blind": f"{f}/24",
        "net_over_rules": data["blind"]["net"],
        "post_disclosure_editor": reference_counts(data["blind"]),
        "native": str(metrics["rehearsed"]) + "/6",
        "human_trial": "pending",
        "model_interview_simulations": len(cards),
        "timed_replays": check_times(data["timing"], data["development"]["rows"]),
        "model_calls_now": 0,
    }


def main():
    root = Path(__file__).resolve().parent
    check(all(not (root / k).is_symlink() for k in (*ASSETS, "manifest.json")))
    manifest = json.loads((root / "manifest.json").read_bytes())
    files = {k: (root / k).read_bytes() for k in ASSETS}
    integrity(manifest, files)
    print(
        json.dumps(
            dict(
                version=VERSION,
                source=manifest["source"],
                **recount(json.loads(files["evidence.json"])),
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
