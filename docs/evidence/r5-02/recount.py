"""Independent paper trail for R5-02. Only JSON and Python's standard library.

Count complete test traces and compare typed outcomes. Never import the model,
run submitted code, or rely on stored grades for the numerator. To repeat the
actual tests in isolation, use the separate full-repository replay command.
"""

from hashlib import sha256
import json
from pathlib import Path


ARMS = ["baseline", "reliable"]


def sha(value):
    raw = json.dumps(
        value, allow_nan=False, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return sha256(raw.encode()).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def located(task, point):
    index = point["choice"]
    if index is None:
        return False
    cite = point["probes"][index]["sites"]["A"]
    return (cite["path"], cite["revision"], cite["start"], cite["symbol"].split(".")[-1]) == (
        task["path"],
        task["parent"],
        task["lines"][0],
        task["symbol"],
    )


def count_arm(entry, arm, public, calls):
    turns = entry["attempts"]
    stats = dict(requests=len(turns), executions=0, public=0, independent=0, tokens=0, model_ms=0)
    for i, row in enumerate(turns):
        receipt = row["turn"]
        check(sha({k: v for k, v in receipt.items() if k != "sha256"}) == receipt["sha256"], "turn")
        stats["tokens"] += receipt["usage"]["total_tokens"]
        stats["model_ms"] += receipt["elapsed_ms"]
        # A refused proposal has no patch. Consume real execution records in order.
        if not row.get("patch"):
            check(row["status"] == "rejected" and not row["executed"], "unaccounted edit")
            continue
        obs = next(calls)["observed"]
        complete = (
            isinstance(obs, list)
            and len(obs) == 4
            and all(
                0 < len(v["events"]) < 256
                and len(v["value"]) == 2
                and v["value"][0] in ("value", "error")
                for v in obs
            )
        )
        check(complete is row["executed"], "missing or incomplete trace")
        if complete:
            check(sha(obs) == sha(row["observed"]), "different execution")
            stats["executions"] += 1
            stats["public"] = int(sha([v["value"] for v in obs]) == sha(public))
        if not complete or stats["public"]:
            check(i + 1 == len(turns), "extra attempt")
    stats["coverage"] = int(stats["executions"] > 0)
    check(bool(entry["program"]) == bool(stats["public"]), arm + " submission")
    return stats


def recount(folder, report=None):
    def read(name):
        return json.loads((folder / (name + ".json")).read_bytes())

    policy = read("policy")
    plan, public, batch, answer = (
        read("blind/" + name) for name in ("plan", "public", "frozen", "controls")
    )
    if report is None:
        report = read("blind/report")
    check(plan["scope"] == "blind" and sha(policy) == plan["policy"], "registration")
    check(sha(public) == plan["public"] and sha(answer) == public["commitment"], "controls")
    check(
        sha(plan) == batch["registration"] and sha(batch["records"]) == batch["seal"], "generation"
    )
    check(sha(batch) == report["batch"], "report")
    keys = [f"F{i:02}" for i in range(1, 25)]
    check(keys == plan["tasks"] == list(public["tickets"]) == list(batch["records"]), "population")
    seen = {}
    records = []
    for i, key in enumerate(keys):
        row = batch["records"][key]
        ticket = public["tickets"][key]
        control = answer["controls"][key]
        point = row["location"]
        check(row["ticket"] == sha(ticket) and len(ticket["inputs"]) == 4, key)
        check(sha(control["after"][:4]) == sha(ticket["expected"]), "public")
        check(
            control["hidden"] == list(range(4, len(control["after"])))
            and len(control["hidden"]) >= 5,
            "partition",
        )
        item = dict(repo=ticket["repo"], located=located(answer["tasks"][key], point))
        check(list(row["arms"]) == plan["order"][key] == (ARMS[::-1] if i % 2 else ARMS), "order")
        # The locator runs before either arm. Unsupported signatures consume no trace.
        probes = sum(p.get("skip") in (None, "no_trace") for p in point["probes"])
        calls = iter(row["calls"][probes:])
        for arm, entry in row["arms"].items():
            n = len(entry["attempts"])
            check(1 <= n <= 3 if point["choice"] is not None else n == 0, "attempts")
            stats = count_arm(entry, arm, ticket["expected"], calls)
            if item["located"] and stats["public"]:
                got = report["observations"][key][arm]
                seen.setdefault(key, {})[arm] = got
                expected = control["after"][4:]
                check(len(got) == len(expected), "incomplete held inputs")
                stats["independent"] = int(sha(got) == sha(expected))
            item[arm] = stats
        check(next(calls, None) is None, "unused trace")
        records.append(item)
    check(sha(seen) == sha(report["observations"]), "observations")
    check(sum(r["located"] for r in records) == report["correct_locations"], "locations")
    for arm in ARMS:
        for field in records[0][arm]:
            value = sum(r[arm][field] for r in records)
            check(value == report["totals"][arm][field], arm + " " + field)
    return records


def rate(records, arm):
    requests = sum(r[arm]["requests"] for r in records)
    count = sum(r[arm]["executions"] for r in records)
    return f"{count}/{requests} ({count / requests:.2%})" if requests else "n/a"


if __name__ == "__main__":
    items = recount(Path(__file__).resolve().parent)
    print("24 道新题，按完整公开执行记录复算")
    for version, name in zip(("R5-01", "R5-02"), ARMS, strict=True):
        public = sum(r[name]["public"] for r in items)
        independent = sum(r[name]["independent"] for r in items)
        print(version, rate(items, name), f"公开 {public}/24  独立 {independent}/24")
    print("逐一排除一个仓库时的执行率，供判断样本构成的影响")
    for repo in sorted({r["repo"] for r in items}):
        subset = [r for r in items if r["repo"] != repo]
        print(f"排除 {repo}", *(rate(subset, k) for k in ARMS))
