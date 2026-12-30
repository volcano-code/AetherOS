"""Explain paired outcomes, correction quality and sensitivity to repository mix."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_response_study import EV, read, same, fingerprint
from scripts.aetheros_response_score import recount, sign
from scripts.aetheros_portfolio_report import PROJECTS


def sensitivity(pairs):
    """Count one result per repository; omit whole clusters rather than individual tasks."""
    groups = defaultdict(Counter)
    for repo, rules, hybrid in pairs:
        groups[repo].update(total=1, rules=int(rules), hybrid=int(hybrid))
    n = sum(c["total"] for c in groups.values())
    net = sum(c["hybrid"] - c["rules"] for c in groups.values())
    wins = losses = 0
    result = []
    for repo, c in sorted(groups.items()):
        delta = c["hybrid"] - c["rules"]
        wins += int(delta > 0)
        losses += int(delta < 0)
        excluded = (net - delta) / (n - c["total"]) if n > c["total"] else None
        result.append((repo, c["total"], c["rules"], c["hybrid"], excluded))
    return result, wins, losses, sign(wins, losses)


def status(row):
    if row["error"]:
        return row["error"]
    if row["rejected"]:
        return row["rejected"][0][-1]
    return "已执行" if row["executed"] else "未执行"


def describe(arm):
    if not arm["public"]:
        return f"{arm['runs']} 次，未提交"
    origin = "规则" if arm["origin"] == "rules" else "模型"
    if arm["strict"]:
        return origin + " · **双验通过**"
    return origin + " · " + ("保留失败" if not arm["held"] else "保留通过") + " · " + arm["native"]


def rounds(record):
    rows = record["rows"]
    out = Counter(called=int(bool(rows)), edited=int(any(r["executed"] for r in rows)))
    if len(rows) == 2:
        first, second = rows
        out.update(retried=1, revised=int(second["executed"]), after_run=int(first["executed"]))
        if first["answer"] and second["answer"]:
            out["identical"] = int(
                fingerprint(first["answer"]["edits"]) == fingerprint(second["answer"]["edits"])
            )
        arm = record["arms"]["hybrid"]
        if arm["choice"] is not None:
            out["rescued"] = int(arm["attempts"][arm["choice"]]["round"] == 2)
    return out


def render():
    plan, tickets, answers, batch, checks, report = [
        read(EV / (key + ".json"))
        for key in ("plan", "tickets", "answers", "batch", "checks", "report")
    ]
    same(recount(plan, tickets, answers, batch, checks), report)
    c = report["common"]
    lines = [
        "# R5-10 逐题验收",
        "",
        f"共 {c['tasks']} 题。初步命中 {c['matched']} 题，父版实际输出完全一致 {c['reproduced']} 题，同时定位正确 {c['located']} 题。未复现、未提交和环境阻塞均留在分母。",
        "",
        "| 历史任务 | 命中函数 | 模型首轮 / 纠错 | 纯规则 | 协同 |",
        "|---|---|---|---|---|",
    ]
    pairs = []
    count = Counter()
    for k, ticket in tickets.items():
        repo = ticket["repo"]
        url = "https://github.com/" + PROJECTS[repo] + "/commit/" + answers[k]["fixed"]
        case = report["cases"][k]
        record = batch["cases"][k]
        rows = record["rows"]
        func = record["probes"][-1]["cite"]["symbol"] if record["info"] else "未复现"
        if record["info"] and not case["located"]:
            func += "（未核准）"
        rule, hybrid = (case["arms"][a] for a in ("rules", "hybrid"))
        pairs.append((repo, rule["strict"], hybrid["strict"]))
        outcome = rounds(record)
        if outcome["rescued"] and hybrid["strict"]:
            count["strict"] += 1
            count["repaired_after_execution"] += outcome["after_run"]
        count.update(outcome)
        stages = " / ".join(status(r) for r in rows) or "未调用"
        lines.append(
            f"| [{k} · {repo}]({url}) | `{func}` | {stages} | {describe(rule)} | {describe(hybrid)} |"
        )
    lines += [
        "",
        "## 执行和纠错",
        "",
        f"{plan['model']['name']} 共 {c['requests']} 次请求，{c['tokens']:,} token，推理耗时 {c['elapsed_ms'] / 1000:.1f} 秒。{count['called']} 题调用模型，{count['edited']} 题执行过模型补丁。",
        "",
        f"进入第二轮 {count['retried']} 题，其中 {count['after_run']} 题的首个模型补丁完成了执行。两轮编辑内容完全相同 {count['identical']} 题。第二轮执行新补丁 {count['revised']} 题，公开通过 {count['rescued']} 题，严格通过 {count['strict']} 题，其中执行失败后修复 {count['repaired_after_execution']} 题，首轮未执行而次轮恢复 {count['strict'] - count['repaired_after_execution']} 题。",
        "",
        "## 配对比较",
        "",
        "| 判据 | 纯规则 | 协同 | 协同独胜 | 规则独胜 | 双侧精确 p |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, label in (("held", "定位及保留输入"), ("strict", "再通过上游变更测试")):
        pair = report["pairs"]["hybrid"][key]
        a, b = (report["totals"][arm][key] for arm in ("rules", "hybrid"))
        lines.append(
            f"| {label} | {a} | {b} | {pair['wins']} | {pair['losses']} | {pair['p']:.4f} |"
        )
    groups, wins, losses, p = sensitivity(pairs)
    lines += [
        "",
        "## 删除一个仓库后的严格通过率差值",
        "",
        "每次从原样本排除整仓，重新计算协同减规则的百分点差值。此项用于检查结果是否依赖单一仓库。",
        "",
        "| 仓库 | 题数 | 纯规则 | 协同 | 排除该仓后差值 |",
        "|---|---:|---:|---:|---:|",
    ]
    for repo, n, r, h, left in groups:
        delta = "无剩余题" if left is None else f"{left * 100:+.1f}"
        lines.append(f"| {repo} | {n} | {r} | {h} | {delta} |")
    lines += [
        "",
        f"按仓库比较严格通过数，协同 {wins} 胜 {losses} 负，双侧精确符号检验 p={p:.4f}。平局不参与检验。样本为便利样本，仓库内题目可能相关。",
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render()
    if args.check:
        same(text, (EV / "cases.md").read_text())
    else:
        with (EV / "cases.md").open("x") as f:
            f.write(text)
