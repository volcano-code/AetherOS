"""Summarize a private, chronological adoption log. Never contact participants."""

import argparse
import csv
from collections import Counter
from datetime import date
import json
import re
from pathlib import Path

FIELDS = """sequence ticket user project baseline version received in_scope reason consent
reproduced independent_prepared approved independent_pass regression_pass patch
adopted manual_edit day7 day30 reopened rolled_back related_regression lost
severe_incident elapsed_minutes help_minutes""".split()
DATES = {"received", "adopted", "day7", "day30"}
FLAGS = set(
    "in_scope consent reproduced independent_prepared approved independent_pass regression_pass manual_edit reopened rolled_back related_regression lost severe_incident".split()
)
REASONS = {"supported", "language", "license", "permission", "environment", "scope"}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def lower(success, n):
    """Descriptive Wilson bound; does not adjust for clustering."""
    if not n:
        return None
    z = 1.959963984540054
    p = success / n
    return max(
        0,
        (p + z * z / (2 * n) - z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
        / (1 + z * z / n),
    )


def validate(raw, number, asof):
    require(set(raw) == set(FIELDS) and all(type(v) is str for v in raw.values()), "bad fields")
    require(raw["sequence"] == str(number), "missing or reordered row")
    for key in ("ticket", "user", "project"):
        require(re.fullmatch(r"[A-Za-z0-9_-]{8,32}", raw[key]), "anonymous IDs required")
    for key in ("baseline", "version"):
        require(re.fullmatch("[0-9a-f]{40}", raw[key]), "full Git revisions required")
    require(not raw["patch"] or re.fullmatch("[0-9a-f]{64}", raw["patch"]), "invalid patch digest")
    require(
        raw["reason"] in REASONS
        and raw["in_scope"] in ("yes", "no")
        and (raw["in_scope"] == "yes") == (raw["reason"] == "supported"),
        "scope mismatch",
    )
    require(raw["consent"] == "yes", "no participant consent")
    row = dict(raw)
    for key in FLAGS:
        require(raw[key] in ("", "yes", "no"), "invalid flag")
        row[key] = {"": None, "yes": True, "no": False}[raw[key]]
    for key in DATES:
        row[key] = date.fromisoformat(raw[key]) if raw[key] else None
        require(not row[key] or row[key] <= asof, "future observation")
    for key in ("elapsed_minutes", "help_minutes"):
        require(not raw[key] or re.fullmatch("[0-9]{1,7}", raw[key]), "invalid minutes")
        row[key] = int(raw[key]) if raw[key] else None
    start, adopt = row["received"], row["adopted"]
    require(start and (not adopt or start <= adopt), "invalid adoption date")
    for key, n in (("day7", 7), ("day30", 30)):
        require(not row[key] or (adopt and (row[key] - adopt).days >= n), "premature follow-up")
    require(
        not (row["day7"] and row["day30"]) or row["day7"] <= row["day30"], "invalid follow-up order"
    )
    return row


def state(row, asof):
    if not row["in_scope"]:
        return "excluded"
    checks = (
        "reproduced",
        "independent_prepared",
        "approved",
        "independent_pass",
        "regression_pass",
    )
    risks = (
        "manual_edit",
        "reopened",
        "rolled_back",
        "related_regression",
        "lost",
        "severe_incident",
    )
    if any(row[k] for k in risks) or any(row[k] is False for k in checks):
        return "unsolved"
    day = row["adopted"]
    if not day:
        return "pending" if (asof - row["received"]).days <= 7 else "unsolved"
    if (day - row["received"]).days > 7:
        return "unsolved"
    if (asof - day).days < 30:
        return "pending"
    complete = (
        all(row[k] is True for k in checks)
        and all(row[k] is False for k in risks)
        and row["patch"]
        and row["day7"]
        and row["day30"]
        and row["elapsed_minutes"] is not None
        and row["help_minutes"] is not None
    )
    return "stable" if complete else "unsolved"


def summarize(records, asof, formal=False):
    rows = [validate(r, n, asof) for n, r in enumerate(records, 1)]
    require(len({r["ticket"] for r in rows}) == len(rows), "duplicate ticket")
    require(all(a["received"] <= b["received"] for a, b in zip(rows, rows[1:])), "reordered dates")
    selected = [r for r in rows if r["in_scope"]]
    if formal:
        require(len({r["version"] for r in rows}) <= 1, "version drift")
        require(len(selected) <= 100, "close the two registered windows before opening a new log")
    labels = [state(r, asof) for r in selected]
    n = len(selected)
    wins = labels.count("stable")
    windows = [labels[:50], labels[50:]] if formal else []
    users = Counter(r["user"] for r in selected)
    projects = Counter(r["project"] for r in selected)
    return dict(
        mode="formal" if formal else "pilot",
        as_of=asof.isoformat(),
        received=len(rows),
        in_scope=n,
        coverage=n / len(rows) if rows else None,
        users=len(users),
        projects=len(projects),
        largest_project_share=max(projects.values()) / n if n else None,
        largest_user_share=max(users.values()) / n if n else None,
        stable=wins,
        pending=labels.count("pending"),
        unsolved=labels.count("unsolved"),
        stable_rate=wins / n if n else None,
        all_rate=wins / len(rows) if rows else None,
        descriptive_wilson_lower=lower(wins, n),
        windows=[
            dict(n=len(w), stable=w.count("stable"), pending=w.count("pending")) for w in windows
        ],
        event_counts={
            k: sum(r[field] is v for r in selected)
            for k, (field, v) in dict(
                rejected=("approved", False),
                independent_failed=("independent_pass", False),
                manual_edit=("manual_edit", True),
                lost=("lost", True),
                reopened=("reopened", True),
                rolled_back=("rolled_back", True),
                related_regression=("related_regression", True),
            ).items()
        },
        pause=any(r["severe_incident"] for r in rows),
        minutes={
            k: dict(
                observed=sum(r[k] is not None for r in selected),
                total=sum(r[k] or 0 for r in selected),
            )
            for k in ("elapsed_minutes", "help_minutes")
        },
    )


def prepare(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in ("pilot", "formal"):
        with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
            csv.writer(f).writerow(FIELDS)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("operation", choices=("prepare", "pilot", "formal"))
    cli.add_argument("folder", type=Path)
    cli.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    args = cli.parse_args()
    if args.operation == "prepare":
        prepare(args.folder)
    else:
        with (args.folder / (args.operation + ".csv")).open(encoding="utf-8-sig", newline="") as f:
            data = csv.DictReader(f)
            require(data.fieldnames == FIELDS, "wrong columns")
            print(json.dumps(summarize(data, args.as_of, args.operation == "formal"), indent=2))
