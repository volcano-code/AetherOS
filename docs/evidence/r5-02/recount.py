"""Independent paper trail for R5-02. Only JSON and Python's standard library.

Count complete test traces and compare typed outcomes. Never import the model,
run submitted code, or rely on stored grades for the numerator. To repeat the
actual tests in isolation, use the separate full-repository replay command.
"""

from hashlib import sha256
import json
from pathlib import Path


ARMS = ["baseline", "reliable"]
EXTENSION = ["reliable", "scoped"]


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
    stats = dict(
        requests=len(turns),
        executions=0,
        public=0,
        independent=0,
        tokens=0,
        model_ms=0,
        prompt_tokens=0,
        completion_tokens=0,
        complete_rejections=0,
        unconfirmed=0,
        contacted=int(bool(turns)),
        first_executions=0,
        first_pass=0,
    )
    for i, row in enumerate(turns):
        receipt = row["turn"]
        check(sha({k: v for k, v in receipt.items() if k != "sha256"}) == receipt["sha256"], "turn")
        usage = receipt["usage"]
        for key in ("prompt_tokens", "completion_tokens"):
            check(type(usage[key]) is int and usage[key] >= 0, "token count")
            stats[key] += usage[key]
        total = usage["prompt_tokens"] + usage["completion_tokens"]
        check(type(usage["total_tokens"]) is int and total == usage["total_tokens"], "token sum")
        check(type(receipt["elapsed_ms"]) is int and receipt["elapsed_ms"] >= 0, "latency")
        stats["tokens"] += total
        stats["model_ms"] += receipt["elapsed_ms"]
        # A refused proposal has no patch. Consume real execution records in order.
        if not row.get("patch"):
            check(row["status"] == "rejected" and row["executed"] is False, "unaccounted edit")
            stats["complete_rejections"] += 1
            continue
        call = next(calls, None)
        check(call is not None, "missing execution trace")
        obs = call["observed"]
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
            check(
                row["status"] == ("public_pass" if stats["public"] else "failed"), "public verdict"
            )
            if not i:
                stats["first_executions"] = 1
                stats["first_pass"] = stats["public"]
        else:
            check(row["status"] == "inconclusive", "unconfirmed trace")
            stats["unconfirmed"] += 1
        if not complete or stats["public"]:
            check(i + 1 == len(turns), "extra attempt")
    stats["coverage"] = int(stats["executions"] > 0)
    stats["executed_after_rejection"] = stats["coverage"] - stats["first_executions"]
    stats["corrected_after_execution"] = int(stats["public"] and stats["executions"] > 1)
    check(bool(entry["program"]) == bool(stats["public"]), arm + " submission")
    return stats


def count_changes(totals, rows, ticket):
    """Count executions changing observable behaviour, distinct from edited text."""
    before = list(map(sha, ticket["actual"]))
    expected = list(map(sha, ticket["expected"]))
    prior = [a == b for a, b in zip(before, expected, strict=True)]
    for row in rows:
        if not row["executed"]:
            continue
        now = [sha(o["value"]) for o in row["observed"]]
        after = [a == b for a, b in zip(now, expected, strict=True)]
        totals["same_output"] += int(before == now)
        totals["net_improvement"] += int(sum(after) > sum(prior))
        pairs = set(zip(prior, after, strict=True))
        totals["improved"] += int((False, True) in pairs)
        totals["new_regression"] += int((True, False) in pairs)


def controls_ok(control):
    """Check that the held rows distinguish an incomplete fix from upstream."""
    before, after, partial = ([sha(x) for x in control[k]] for k in ("before", "after", "mutated"))
    check(
        len(partial) == len(after) == len(before)
        and control["public"] == list(range(4))
        and all(before[i] != after[i] for i in range(3))
        and before[3] == after[3]
        and before[4:] != after[4:]
        and any(b == a for b, a in zip(before[4:], after[4:]))
        and partial[:4] == after[:4]
        and partial[4:] != after[4:],
        "calibration",
    )


def compare_pairs(keys, records, arms, extension):
    """Regroup tasks using the outcomes we derived, including missed locations."""
    fields = ["independent"] if extension else ["executions", "public", "independent"]
    a, b = arms
    left, right = arms if extension else [arm + "_only" for arm in arms]
    result = {}
    for field in fields:
        groups = {"both": [], left: [], right: [], "neither": []}
        for key, rec in zip(keys, records, strict=True):
            flags = bool(rec[a][field]), bool(rec[b][field])
            label = {
                (True, True): "both",
                (True, False): left,
                (False, True): right,
                (False, False): "neither",
            }[flags]
            groups[label].append(key)
        result[field] = groups
    return result["independent"] if extension else result


def recount(folder, report=None, *, extension=False):
    def read(name):
        return json.loads((folder / (name + ".json")).read_bytes())

    prefix = "extension/" if extension else "blind/"
    arms = EXTENSION if extension else ARMS
    settings = read("policy")
    policy = read("extension/policy") if extension else settings
    plan, public, batch, answer = (
        read(prefix + name) for name in ("plan", "public", "frozen", "controls")
    )
    if report is None:
        report = read(prefix + "report")
    if extension:
        old = read("blind/public")
        check(plan["primary"] == policy["primary"] == sha(old), "primary cohort")
        check(policy["inherited"] == sha(read("policy")), "parent policy")
        earlier = {t["parent"] for t in old["tickets"].values()}
        check(not earlier.intersection(t["parent"] for t in public["tickets"].values()), "overlap")
    check(plan["scope"] == "blind" and sha(policy) == plan["policy"], "registration")
    check(sha(public) == plan["public"] and sha(answer) == public["commitment"], "controls")
    check(
        sha(plan) == batch["registration"] and sha(batch["records"]) == batch["seal"], "generation"
    )
    check(sha(batch) == report["batch"], "report")
    n_tasks = len(plan["tasks"])
    check(12 <= n_tasks <= 16 if extension else n_tasks == 24, "cohort size")
    keys = [f"F{i:02}" for i in range(1, n_tasks + 1)]
    check(keys == list(answer["controls"]) == list(answer["tasks"]), "tasks")
    adapted = 0
    check(keys == plan["tasks"] == list(public["tickets"]) == list(batch["records"]), "population")
    seen = {}
    records = []
    receipts = set()
    effects = {
        arm: dict(same_output=0, improved=0, new_regression=0, net_improvement=0) for arm in arms
    }
    check(set(report["totals"]) == set(arms) and list(report["tasks"]) == keys, "report population")
    for i, key in enumerate(keys):
        row = batch["records"][key]
        ticket = public["tickets"][key]
        control = answer["controls"][key]
        controls_ok(control)
        point = row["location"]
        task = answer["tasks"][key]
        grade = report["tasks"][key]
        check(
            key == task["id"] == row["key"]
            and task["parent"] == ticket["parent"]
            and task["repo"].split("/")[-1] == ticket["repo"]
            and task["repo"] == grade["repo"]
            and task["qualified"] == grade["target"]
            and grade["located"] is located(task, point),
            "case identity",
        )
        check(row["ticket"] == sha(ticket) and len(ticket["inputs"]) == 4, key)
        check(sha(control["rows"][:4]) == sha(ticket["inputs"]), "public inputs")
        check(sha(control["before"][:4]) == sha(ticket["actual"]), "parent")
        check(sha(control["after"][:4]) == sha(ticket["expected"]), "public")
        check(
            len(control["before"]) == len(control["after"]) == len(control["rows"])
            and len({sha(inp) for inp in control["rows"]}) == len(control["rows"]),
            "distinct inputs",
        )
        if extension:
            group = row["arms"]["scoped"]
            flags = group["scope_hints"]
            check(
                len(flags) == len(group["attempts"]) and all(type(x) is bool for x in flags),
                "planner",
            )
            adapted += sum(flags)
        check(
            control["hidden"] == list(range(4, len(control["after"])))
            and len(control["hidden"]) >= 5,
            "partition",
        )
        item = dict(repo=ticket["repo"], located=located(answer["tasks"][key], point))
        check(list(row["arms"]) == plan["order"][key] == (arms[::-1] if i % 2 else arms), "order")
        # The locator runs before either arm. Unsupported signatures consume no trace.
        probes = sum(p.get("skip") in (None, "no_trace") for p in point["probes"])
        calls = iter(row["calls"][probes:])
        for arm, entry in row["arms"].items():
            n = len(entry["attempts"])
            check(1 <= n <= 3 if point["choice"] is not None else n == 0, "attempts")
            for i_turn, attempt in enumerate(entry["attempts"]):
                turn = attempt["turn"]
                check(attempt["stage"] == ("correct" if i_turn else "edit"), "round order")
                check(
                    turn["model"] == settings["model"]["pin"]
                    and turn["version"] == settings["runtime"]
                    and turn["usage"]["completion_tokens"] <= settings["options"]["num_predict"]
                    and turn["usage"]["total_tokens"] <= settings["options"]["num_ctx"],
                    "model or budget",
                )
                receipt = turn["sha256"]
                check(receipt not in receipts, "duplicate receipt")
                receipts.add(receipt)
            stats = count_arm(entry, arm, ticket["expected"], calls)
            if item["located"] and stats["public"]:
                got = report["observations"][key][arm]
                seen.setdefault(key, {})[arm] = got
                expected = control["after"][4:]
                check(len(got) == len(expected), "incomplete held inputs")
                stats["independent"] = int(sha(got) == sha(expected))
            turns = entry["attempts"]
            count_changes(effects[arm], turns, ticket)
            if not n:
                status = "no_location"
            elif not item["located"]:
                status = "wrong_location"
            elif stats["public"]:
                status = "passed" if stats["independent"] else "hidden_failed"
            else:
                status = turns[-1]["status"]
            result = dict(
                status=status,
                requests=n,
                executions=stats["executions"],
                public=bool(stats["public"]),
                errors=[t["error"] for t in turns],
            )
            if not extension:
                result["selected"] = [t.get("selected") for t in turns]
            check(sha(result) == sha(grade["arms"][arm]), "per-task result")
            item[arm] = stats
        check(next(calls, None) is None, "unused trace")
        records.append(item)
    check(sha(seen) == sha(report["observations"]), "observations")
    check(
        sha(compare_pairs(keys, records, arms, extension)) == sha(report["paired"]),
        "paired outcomes",
    )
    check(sha(sum(r["located"] for r in records)) == sha(report["correct_locations"]), "locations")
    if extension:
        check(sha(report["adapted_requests"]) == sha(adapted), "planner count")
    for arm in arms:
        totals = report["totals"][arm]
        derived = {field: sum(r[arm][field] for r in records) for field in records[0][arm]}
        calls = derived["requests"]
        rate = round(derived["executions"] / calls, 6) if calls else None
        derived.update(execution_rate=rate, tasks=n_tasks, paid_calls=0)
        for field, value in derived.items():
            check(sha(value) == sha(totals[field]), arm + " " + field)
        check(sha(effects[arm]) == sha(totals["public_effects"]), arm + " public effects")
    return records


def rate(records, arm):
    requests = sum(r[arm]["requests"] for r in records)
    count = sum(r[arm]["executions"] for r in records)
    return f"{count}/{requests} ({count / requests:.2%})" if requests else "n/a"


def show(folder, extension=False):
    items = recount(folder, extension=extension)
    arms = EXTENSION if extension else ARMS
    label = "补充验证" if extension else "首批盲测"
    versions = ("R5-02.1", "R5-02.2") if extension else ("R5-01", "R5-02.1")
    print(f"{label}共 {len(items)} 道，按完整公开执行记录复算")
    for version, name in zip(versions, arms, strict=True):
        public = sum(r[name]["public"] for r in items)
        independent = sum(r[name]["independent"] for r in items)
        print(
            version,
            rate(items, name),
            f"公开 {public}/{len(items)}  独立 {independent}/{len(items)}",
            f"执行后纠正到公开通过 {sum(r[name]['corrected_after_execution'] for r in items)} 题",
        )
    print("逐一排除一个仓库时的执行率，供判断样本构成的影响")
    for repo in sorted({r["repo"] for r in items}):
        subset = [r for r in items if r["repo"] != repo]
        print(f"排除 {repo}", *(rate(subset, k) for k in arms))


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    show(root)
    show(root, extension=True)
