"""Build a readable public/held/upstream ledger, with a paired exact sign test."""

import argparse
from math import comb
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_contrast_study import EV, read, same

REPOS = {
    "more-itertools": "more-itertools/more-itertools",
    "boltons": "mahmoud/boltons",
    "humanize": "python-humanize/humanize",
}


def sign(wins, losses):
    n = wins + losses
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n)


def outcome(r):
    if not r["public"]:
        return r["error"]
    if not r["held"]:
        return "保留失败 / " + r["native"]
    if r["strict"]:
        return "**双验通过**"
    return "保留通过 / " + r["native"]


def render(tickets, answers, report):
    arms = list(report["totals"])
    labels = {"rules": "纯规则", "q8": "Qwen3 8B", "r32": "DeepSeek-R1 32B", "coder": "本地 Coder"}
    lines = [
        "# R5-08 逐题结果",
        "",
        "双验通过要求独立保留输入和上游测试同时通过。未提交的格子给出公开阶段停止原因。链接指向本次历史修复。",
        "",
        "| 缺陷 | 入口 | " + " | ".join(labels[a] for a in arms) + " |",
        "|---|---|" + "---|" * len(arms),
    ]
    for k, t in tickets.items():
        url = "https://github.com/" + REPOS[t["repo"]] + "/commit/" + answers[k]["fixed"]
        cells = [outcome(report["cases"][k][a]) for a in arms]
        lines.append(
            f"| [{k} · {t['repo']}]({url}) | `{t['symbol']}` | " + " | ".join(cells) + " |"
        )
    lines.extend(
        [
            "",
            "## 同题配对",
            "",
            "每项只计一组通过、另一组失败的题。双侧精确符号检验只使用这些差异题。没有差异时记为 1。小样本中 p 值大不能证明两者等效。",
            "",
            "| 模型对纯规则 | 验收条件 | 仅模型通过 | 仅规则通过 | 双侧 p |",
            "|---|---|---:|---:|---:|",
        ]
    )
    for a, metrics in report["pairs"].items():
        for criterion, d in metrics.items():
            metric = "保留" if criterion == "held" else "双验"
            lines.append(
                f"| {labels[a]} | {metric} | {d['wins']} | {d['losses']} | {sign(**d):.4f} |"
            )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = render(*(read(EV / (p + ".json")) for p in ("tickets", "answers", "report")))
    dest = EV / "cases.md"
    if args.check:
        same(dest.read_text(), text)
    else:
        with dest.open("x") as out:
            out.write(text)
