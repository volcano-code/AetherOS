"""Per-Issue drill-down from verified R5-09 evidence. No inference."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_portfolio_study import EV, read, same

PROJECTS = {
    "click": "pallets/click",
    "packaging": "pypa/packaging",
    "python-dotenv": "theskumar/python-dotenv",
    "boltons": "mahmoud/boltons",
    "humanize": "python-humanize/humanize",
    "more-itertools": "more-itertools/more-itertools",
}


def cell(row):
    origin = {"rules": "规则", "model": "模型", None: ""}[row["origin"]]
    if not row["public"]:
        return f"{row['runs']} 次，未提交"
    status = "双验通过" if row["strict"] else "保留未过" if not row["held"] else row["native"]
    return f"{row['runs']} 次，{origin} · {status}"


def render():
    report = read(EV / "report.json")
    batch = read(EV / "batch.json")
    answers = read(EV / "answers.json")
    tickets = read(EV / "tickets.json")
    lines = [
        "# R5-09 逐题复核",
        "",
        "次数统计实际完整执行的候选。双验要求目标位置正确、保留输入匹配且上游变更测试通过。链接指向历史修复。",
        "",
        "| 任务 | 实际定位 | 纯规则 | 纯模型 | 协同 |",
        "|---|---|---|---|---|",
    ]
    for k, item in tickets.items():
        ans = answers[k]
        row = report["cases"][k]
        record = batch["cases"][k]
        target = record["probes"][-1]["cite"]["symbol"] if record["info"] else "未复现"
        url = "https://github.com/" + PROJECTS[item["repo"]] + "/commit/" + ans["fixed"]
        lines.append(
            f"| [{k} · {item['repo']}]({url}) | `{target}` | "
            + " | ".join(cell(v) for v in row["arms"].values())
            + " |"
        )
    lines += [
        "",
        "## 相对规则的逐题差异",
        "",
        "胜负仅计一组通过的任务。双侧精确符号检验只使用差异题，样本不足以证明等效。",
        "",
        "| 策略 | 条件 | 胜 | 负 | 双侧 p |",
        "|---|---|---:|---:|---:|",
    ]
    for arm, rows in report["pairs"].items():
        for metric, d in rows.items():
            lines.append(f"| {arm} | {metric} | {d['wins']} | {d['losses']} | {d['p']:.4f} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    dest = EV / "cases.md"
    if args.check:
        same(render(), dest.read_text())
    else:
        with dest.open("x") as f:
            f.write(render())
