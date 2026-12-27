"""Recount only after sealing. Never award a location for an ambiguous or unexecuted hit."""

from . import twentyone as study
from .admission import require
from .admit_runner import fingerprint

SKIPS = {"unsupported", "receiver", "signature"}
OBSERVED = {"matched", "different_actual", "no_failure", "incompatible"}
DENSE = {"dense", "merged", "full"}


def position(items, item):
    return items.index(item) + 1 if item in items else None


def assess(arm, target):
    order, top = arm["order"], arm["top"]
    probes, selected, why = arm["probes"], arm["selected"], arm["reason"]
    require(
        all(type(i) is int and i >= 0 for i in [*order, *top])
        and len(set(order)) == len(order)
        and set(top) <= set(order)
        and len(set(top)) == len(top) == len(probes) == min(study.search.MAX_PROBES, len(order))
        and set(probes) <= SKIPS | OBSERVED | {"no_trace"}
        and len(arm["calls"]) == sum(p not in SKIPS for p in probes)
        and type(arm["unseen"]) is int
        and arm["unseen"] >= 0,
        "invalid candidate order or probe budget",
    )
    matches = [i for i, state in zip(top, probes) if state == "matched"]
    require(
        (not matches and selected is None and why == "not_located")
        or (matches and selected is None and why == "ambiguous")
        or (
            type(selected) is int
            and selected in matches
            and (
                why in {"qualified", "caller"}
                or (why == "observed" and len(matches) == 1 and not arm["unseen"])
            )
        ),
        "unsupported selection",
    )
    rank = position(top, target)
    state = probes[rank - 1] if rank else None
    return dict(
        candidates=len(order),
        recalled=target in order,
        rank=rank,
        probe_rank=rank if state and state not in SKIPS else None,
        observed_rank=rank if state in OBSERVED else None,
        slots=len(top),
        executions=len(arm["calls"]),
        matched=len(matches),
        first_correct=bool(matches and matches[0] == target),
        correct=selected == target,
        selected=selected,
        stop=why if selected is None else None,
    )


def legacy_ranks():
    rows = study.load(study.GUIDED / "comparison.json")["by_task"]
    return {r["task"]: r["search"] for r in rows}


def is_target(t, cite):
    return (
        cite["revision"] == t["parent"]
        and cite["path"] == t["path"]
        and cite["start"] == t["lines"][0]
        and cite["symbol"].split(".")[-1] == t["symbol"]
    )


def archived():
    entries = study.load(study.GUIDED / "frozen.json")["records"]
    ranks = legacy_ranks()
    rows = {}
    for t in study.base.tasks():
        k = t["id"]
        loc = entries[k]["audit"]["location"]
        probes, choice = loc["probes"], loc["choice"]
        target = ranks[k]["target"]
        search = loc["search"]
        rank = position(study.search.top(search), target)
        require(
            rank == ranks[k]["reranked"]
            and position(search["order"], target) == ranks[k]["retrieved"],
            "legacy order changed",
        )
        attempted = [i for i, p in enumerate(probes) if is_target(t, p["sites"]["A"])]
        correct = choice is not None and choice in attempted
        rows[k] = dict(
            candidates=len(search["order"]),
            recalled=target in search["order"],
            rank=rank,
            probe_rank=rank if attempted else None,
            observed_rank=rank if any("observations" in probes[i] for i in attempted) else None,
            slots=len(probes),
            executions=sum(p.get("skip") != "signature" for p in probes),
            correct=correct,
            first_correct=None,
            stop="not_located" if choice is None else None,
            encoder_ms=search["encoder"]["encode_ms"],
            probe_ms=None,
            rank_us=None,
        )
    return rows


def aggregate(items):
    def total(k):
        return None if any(r[k] is None for r in items) else sum(r[k] for r in items)

    return dict(
        tasks=len(items),
        candidates=total("candidates"),
        recalled=total("recalled"),
        top8=sum(r["rank"] is not None for r in items),
        probed=sum(r["probe_rank"] is not None for r in items),
        observed=sum(r["observed_rank"] is not None for r in items),
        correct=total("correct"),
        first_correct=total("first_correct"),
        ambiguous=sum(r["stop"] == "ambiguous" for r in items),
        wrong=sum(not r["correct"] and r["stop"] is None for r in items),
        not_located=sum(r["stop"] == "not_located" for r in items),
        slots=total("slots"),
        executions=total("executions"),
        encoder_ms=total("encoder_ms"),
        rank_us=total("rank_us"),
        probe_ms=total("probe_ms"),
    )


def targets(roots, plan, frozen):
    """Open the labeled definitions only after checking the complete, sealed study."""
    study.validate_seal(plan, frozen)
    labels = {}
    for task, (key, repo, ticket) in zip(study.base.tasks(), study.cohort(roots), strict=True):
        row = frozen["records"][key]
        study.replay_case(repo, ticket, row)
        found = [(i, cite) for i, (cite, *_) in enumerate(repo.index) if is_target(task, cite)]
        require(len(found) == 1, "missing or ambiguous reference position")
        index, cite = found[0]
        labels[key] = dict(index=index, definition=cite)
    return labels


def _case(row, label, old):
    target = label["index"]
    require(
        type(target) is int
        and 0 <= target < row["functions"]
        and all(0 <= i < row["functions"] for a in row["arms"].values() for i in a["order"]),
        "invalid catalog index",
    )
    touched = {str(i) for a in row["arms"].values() for i in a["top"]}
    require(touched == row["citations"].keys(), "incomplete candidate citations")
    if str(target) in touched:
        require(row["citations"][str(target)] == label["definition"], "wrong definition")
    timings = row["timing"]
    elapsed = {p["key"]: n for p, n in zip(row["stream"], timings["probes_ms"], strict=True)}
    metrics = {"legacy": old}
    for name, arm in row["arms"].items():
        metrics[name] = dict(
            assess(arm, target),
            rank_us=timings["rank_us"][name],
            encoder_ms=timings["index_ms"] if name in DENSE else 0,
            probe_ms=sum(elapsed[k] for k in arm["calls"]),
        )
    return metrics


def recount(plan, frozen, labels):
    study.validate_seal(plan, frozen)
    legacy, ranks = archived(), legacy_ranks()
    require(list(labels) == plan["tasks"], "incorrect labels")
    rows = {}
    for t in study.base.tasks():
        k = t["id"]
        ref = labels[k]
        require(
            is_target(t, ref["definition"])
            and ref["index"] == ranks[k]["target"]
            and t["parent"] == ranks[k]["parent"],
            "wrong parent or reference definition",
        )
        rows[k] = _case(frozen["records"][k], ref, legacy[k])
    metrics = {
        name: aggregate([r[name] for r in rows.values()])
        for name in ("legacy", *study.search.ROUTES)
    }
    costs = [r["timing"] for r in frozen["records"].values()]
    physical = sum(len(t["probes_ms"]) for t in costs)
    logical = sum(metrics[n]["executions"] for n in study.search.ROUTES)
    full = metrics["full"]
    changes = {}
    for name in metrics:
        if name == "full":
            continue
        changes[name] = dict(
            gained=[k for k, r in rows.items() if r["full"]["correct"] and not r[name]["correct"]],
            lost=[k for k, r in rows.items() if not r["full"]["correct"] and r[name]["correct"]],
        )
    acceptance = dict(
        at_least_eleven=full["correct"] >= 11,
        retained_baseline=not changes["legacy"]["lost"],
        E08_top8=rows["E08"]["full"]["rank"] is not None,
        E02_resolved_or_stopped=rows["E02"]["full"]["correct"]
        or rows["E02"]["full"]["stop"] == "ambiguous",
    )
    records = list(frozen["records"].values())
    return dict(
        scope=plan["scope"],
        plan=frozen["plan"],
        batch=fingerprint(frozen),
        acceptance=acceptance,
        passed=all(acceptance.values()),
        metrics=metrics,
        changes=changes,
        usage=dict(
            public=plan["public"],
            functions=sum(r["functions"] for r in records),
            index_hits=sum(r["index"]["hits"] for r in records),
            index_misses=sum(r["index"]["misses"] for r in records),
            requests=logical,
            isolated=physical,
            reused=logical - physical,
            generation_calls=0,
            probe_ms=sum(sum(t["probes_ms"]) for t in costs),
            serving_ms=sum(t["serving_ms"] for t in costs),
            per_task_ms=[t["serving_ms"] for t in costs],
            total_ms=sum(t["total_ms"] for t in costs),
        ),
        labels=labels,
        by_task=rows,
    )


def check(plan, frozen, report):
    expected = recount(plan, frozen, report["labels"])
    require(fingerprint(expected) == fingerprint(report), "reported metrics changed")
    return dict(
        batch=expected["batch"],
        metrics=expected["metrics"],
        acceptance=expected["acceptance"],
        passed=expected["passed"],
    )
