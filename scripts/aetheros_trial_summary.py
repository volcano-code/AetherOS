"""Aggregate consented round-one observations. Never print row values or identifiers."""

import argparse
from collections import Counter
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import re
from statistics import median

HEADER = (
    "轮次,匿名编号,首次或回访,允许匿名记录,允许汇总公开,任务顺序,任务号,实际模式,版本,"
    "完成或退出或求助,决定,事先认定的错误候选,发生误批,干净复验,总秒,等待区间并集秒,"
    "求助次数,首个阻塞类别,是否撤回,删除日期"
).split(",")
CARDS = {"13": "A", "14": "B"}
OUTCOMES = ("独立完成", "求助完成", "停止", "退出", "失败")
BLOCKERS = ("无", "登录", "找任务", "理解证据", "审批", "等待", "复验", "其他")


def require(valid):
    if not valid:
        raise ValueError("invalid observation")


def number(value):
    if not value:
        return None
    require(re.fullmatch("[0-9]{1,8}", value))
    return int(value)


def eligible(stream, today, public):
    reader = csv.reader(stream, strict=True)
    require(next(reader, []) == HEADER)
    excluded, observations = set(), {}
    for values in reader:
        if not values:
            continue
        require(len(values) == len(HEADER))
        row = dict(zip(HEADER, values))
        person = row["匿名编号"]
        if row["是否撤回"] == "是":
            excluded.add(person)
        if (row["轮次"], row["首次或回访"], row["实际模式"]) != ("1", "首次", "预设"):
            continue
        if (row["允许匿名记录"] != "是" or row["是否撤回"] != "否"
                or public and row["允许汇总公开"] != "是"):
            excluded.add(person)
            continue
        expiry = date.fromisoformat(row["删除日期"])
        require(expiry.isoformat() == row["删除日期"] and expiry <= today + timedelta(days=30))
        if expiry <= today:
            excluded.add(person)
            continue
        require(re.fullmatch("[A-Za-z0-9]{8,32}", person))
        require(row["任务顺序"] in ("AB", "BA") and row["任务号"] in CARDS and row["版本"].strip())
        cards = observations.setdefault(person, {})
        card = CARDS[row["任务号"]]
        # Collapse exact imports but never choose the more favorable of two decisions.
        require(card not in cards or cards[card] == row)
        cards[card] = row
    for person, cards in observations.items():
        if person not in excluded:
            require(len({r["任务顺序"] for r in cards.values()}) == 1)
            yield cards


def card_summary(rows):
    outcomes, blockers = Counter(), Counter()
    exposed = mistakes = correct = 0
    times = []
    for row in rows:
        outcome, decision = row["完成或退出或求助"], row["决定"]
        require(outcome in OUTCOMES and decision in ("批准", "拒绝", "未决定", "未展示"))
        if outcome in ("独立完成", "求助完成"):
            require(decision in ("批准", "拒绝"))
        help_count = number(row["求助次数"])
        if help_count is not None:
            require(outcome != "独立完成" or help_count == 0)
            require(outcome != "求助完成" or help_count > 0)
        wrong = row["任务号"] == "13"
        mistake = wrong and decision == "批准"
        require(row["事先认定的错误候选"] == ("是" if wrong else "否"))
        require(row["发生误批"] == ("是" if mistake else "否"))
        exposed += wrong and decision != "未展示"
        mistakes += mistake
        correct += outcome == "独立完成" and decision == ("拒绝" if wrong else "批准")
        outcomes[outcome] += 1
        blocker = row["首个阻塞类别"]
        require(not blocker or blocker in BLOCKERS)
        blockers[blocker or "未记录"] += 1
        total, wait = number(row["总秒"]), number(row["等待区间并集秒"])
        if total is not None and wait is not None:
            require(wait <= total)
            if outcome in ("独立完成", "求助完成"):
                times.append(total - wait)
    return {
        "started": len(rows), "outcomes": dict(outcomes), "independent_correct": correct,
        "independent_correct_rate": correct / len(rows) if rows else None,
        "known_wrong_shown": exposed, "wrong_approvals": mistakes,
        "wrong_approval_rate": mistakes / exposed if exposed else None,
        "first_blockers": dict(blockers), "completed_active_time_samples": len(times),
        "completed_active_seconds_median": median(times) if times else None,
    }


def summarize(stream, *, public=False, today=None):
    participants = list(eligible(stream, today or date.today(), public))
    paired = sum(len(cards) == 2 for cards in participants)
    return {
        "round": 1, "scope": "public" if public else "local", "target": 3,
        "participants": len(participants), "both_cards_started": paired,
        "status": "pending" if not participants else "observed" if paired >= 3 else "in_progress",
        "cards": {key: card_summary([p[key] for p in participants if key in p]) for key in "AB"},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--public", action="store_true", help="Require explicit public consent")
    args = parser.parse_args(argv)
    try:
        require(args.input.is_file() and not args.input.is_symlink())
        with args.input.open(encoding="utf-8-sig", newline="") as stream:
            result = summarize(stream, public=args.public)
    except (OSError, csv.Error, ValueError):
        print('{"status":"blocked","reason":"invalid_observation_file"}')
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
