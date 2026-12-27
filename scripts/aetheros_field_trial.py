"""Prepare two offline exercises or aggregate consented observations without identifiers."""

import argparse
from collections import Counter
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import aetheros_trial_ready as ready, aetheros_trial_summary as cards  # noqa: E402

HEADER = (
    "匿名编号,未参与研发,首次或回访,允许匿名记录,允许汇总公开,版本,实际模式,求助次数,"
    "首个阻塞类别,下载交付包,新副本复验,是否撤回,删除日期"
).split(",")
BLOCKERS = (*cards.BLOCKERS, "下载", "启动", "独立验收")
KIT = ROOT / "docs/evidence/r4-26/trial"


def prepare(root):
    """Outside the checkout, non-reusable. Only templates are written."""
    ready.prepare(root)
    for filename in ("consent.md", "C.md"):
        path = root / filename
        path.write_bytes((KIT / filename).read_bytes())
        path.chmod(0o600)
    path = root / "workbench.csv"
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerow(HEADER)
    path.chmod(0o600)


def _review(people):
    wrong = cards.card_summary([p["A"] for p in people if "A" in p])
    right = cards.card_summary([p["B"] for p in people if "B" in p])
    complete = 0
    for person in people:
        if len(person) == 2:
            cards.require(person["A"]["版本"] == person["B"]["版本"])
            complete += all(r["决定"] in ("批准", "拒绝") for r in person.values())
    return dict(
        target=3,
        participants=len(people),
        pairs_decided=complete,
        wrong_shown=wrong["known_wrong_shown"],
        wrong_approvals=wrong["wrong_approvals"],
        wrong_approval_rate=wrong["wrong_approval_rate"],
        correct_shown=sum("B" in p and p["B"]["决定"] != "未展示" for p in people),
        unassisted_correct_approval=right["independent_correct"],
        unassisted_correct_rejection=wrong["independent_correct"],
    )


def _visitors(stream, today, public):
    reader = csv.reader(stream, strict=True)
    cards.require(next(reader, []) == HEADER)
    people, excluded = {}, set()
    for values in reader:
        if not values:
            continue
        cards.require(len(values) == len(HEADER))
        row = dict(zip(HEADER, values))
        key = row["匿名编号"]
        if row["是否撤回"] == "是":
            excluded.add(key)
        if (
            row["实际模式"] != "本地工作台"
            or row["首次或回访"] != "首次"
            or row["未参与研发"] != "是"
        ):
            continue
        if (
            row["是否撤回"] != "否"
            or row["允许匿名记录"] != "是"
            or (public and row["允许汇总公开"] != "是")
        ):
            excluded.add(key)
            continue
        expiry = date.fromisoformat(row["删除日期"])
        cards.require(
            expiry.isoformat() == row["删除日期"] and expiry <= today + timedelta(days=30)
        )
        if expiry <= today:
            excluded.add(key)
            continue
        cards.require(
            re.fullmatch("[a-zA-Z0-9]{8,32}", key) and re.fullmatch("[0-9a-f]{7,40}", row["版本"])
        )
        cards.require(key not in people or people[key] == row)
        people[key] = row
    for key, row in people.items():
        if key not in excluded:
            yield row


def _workbench(rows):
    replay, blockers = Counter(), Counter()
    unassisted = assisted = downloads = 0
    for r in rows:
        prompts = cards.number(r["求助次数"])
        download = r["下载交付包"]
        outcome = r["新副本复验"]
        blocker = r["首个阻塞类别"]
        cards.require(prompts is not None and download in ("是", "否") and blocker in BLOCKERS)
        cards.require(outcome in ("通过", "失败", "退出", "未运行"))
        cards.require(outcome not in ("通过", "失败") or download == "是")
        blockers[blocker] += 1
        downloads += download == "是"
        assisted += prompts > 0
        unassisted += outcome == "通过" and prompts == 0
        replay[outcome] += 1
    return dict(
        target=5,
        participants=len(rows),
        downloads=downloads,
        assisted=assisted,
        replay=dict(replay),
        first_blockers=dict(blockers),
        unassisted_replays=unassisted,
        unassisted_rate=unassisted / len(rows) if rows else None,
    )


def summarize(first, second, *, today, public=False):
    people = list(cards.eligible(first, today, public))
    visitors = list(_visitors(second, today, public))
    # Both cohorts call for first-time users. Keep the join private and reject collisions.
    reviewers = {row["匿名编号"] for pair in people for row in pair.values()}
    cards.require(reviewers.isdisjoint(row["匿名编号"] for row in visitors))
    review = _review(people)
    usage = _workbench(visitors)
    stop = bool(review["wrong_approvals"])
    ready = review["pairs_decided"] >= review["target"] and not stop
    n = usage["participants"]
    if stop:
        status = "stop_for_review"
    elif not review["participants"] and not n:
        status = "pending"
    elif not ready:
        status = "review_in_progress"
    elif n < usage["target"]:
        status = "workbench_in_progress"
    else:
        status = "observed"
    result = dict(
        scope="public" if public else "local",
        status=status,
        review=review,
        workbench=usage,
        goal_met=False
        if stop
        else usage["unassisted_rate"] >= 0.8
        if status == "observed"
        else None,
    )
    if not public:
        # The public subset can omit observations. Only the local review can authorize phase two.
        result["can_start"] = ready
    return result


def report(folder, public):
    with (
        (folder / "observations.csv").open(encoding="utf-8-sig", newline="") as first,
        (folder / "workbench.csv").open(encoding="utf-8-sig", newline="") as second,
    ):
        return summarize(first, second, today=date.today(), public=public)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("prepare").add_argument("folder", type=Path)
    summary = commands.add_parser("summary", allow_abbrev=False)
    summary.add_argument("folder", type=Path)
    summary.add_argument("--public", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            prepare(args.folder)
        else:
            print(json.dumps(report(args.folder, args.public), ensure_ascii=False, indent=2))
    except (ValueError, OSError, csv.Error):
        print("请核对仓库外的新目录、匿名字段和两份记录表。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
