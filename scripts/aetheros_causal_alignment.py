#!/usr/bin/env python3
"""Measure diagnostic overlap only after candidate and outcome verification."""

import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import causal_alignment as align  # noqa: E402
from aetheros.history.admission import save_new, require  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402

EV = align.study.EV
SCOPES = align.report.SCOPES
NAMES = {"direct": "直接编辑", "causal": "根因诊断"}


def _sum(values):
    total = Counter()
    for value in values:
        total.update(value)
    return total


def _line(values):
    return "、".join(k or "回退" for k in values) or "—"


def markdown(data):
    lines = [
        "# 首诊定位与多轮修复",
        "",
        "[附加分析约定](alignment-protocol.md)在生成期间、保留判分前登记。"
        "按每个函数内部的相对行号对齐语句。只有上游替换或删除了原语句，才能比较位置。"
        "若上游只新增保护条件，不给相邻行算命中。位置重合不能证明根因正确，保留判分不受这项分析影响。",
        "",
        "## 各轮累计通过的题数",
        "",
        "| 任务 | 策略 | 首次编辑后 | 两次编辑内 | 三次编辑内 | 仅校验拒绝后恢复 | 执行失败后恢复 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    scopes = list(SCOPES.items()) + [("total", "合计")]
    for scope, title in scopes:
        for name, version in NAMES.items():
            m = _sum(g["progress"][name] for k, g in data.items() if k == scope or scope == "total")
            lines.append(
                f"| {title} | {version} | {m['1']} | {m['2']} | {m['3']} | {m['after_rejection']} | {m['after_failure']} |"
            )
    lines.extend(
        [
            "",
            "## 诊断和执行位置",
            "",
            "下表按题计。入选指首诊可选项包含至少一处参照语句。首位指列表中排第一的位置。"
            "首诊及末次有效诊断只计模型返回的有效位置，跳过回退。执行列统计至少一次完整执行触及该位置的任务。"
            "转入或转出仅统计两次诊断均有效的任务。",
            "",
            "| 任务 | 首诊选项 | 可比 | 入选 | 首位 | 首诊 | 末次有效诊断 | 直接执行 | 诊断后执行 | 两次有效 | 转入 | 转出 |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for scope, title in scopes:
        for key, label in (("all", "全部"), ("forced", "仅一个"), ("multiple", "两个及以上")):
            counts = _sum(
                g["choice"][key] for k, g in data.items() if k == scope or scope == "total"
            )
            values = " | ".join(
                str(counts[x])
                for x in (
                    "changed",
                    "choice",
                    "ranked",
                    "first",
                    "last",
                    "direct",
                    "causal",
                    "reassessed",
                    "moved_in",
                    "moved_out",
                )
            )
            lines.append(f"| {title} | {label} | {values} |")
    for scope, title in SCOPES.items():
        values = data[scope]
        counts = values["choice"]["all"]
        lines.extend(
            [
                "",
                f"## {title}",
                "",
                "，".join(f"{v} {counts.get(k, 0)} 题" for k, v in align.KINDS.items()) + "。",
                "",
                "| 任务 | 上游改动原位置 | 首诊可选项 | 模型诊断顺序 | 直接执行 | 诊断后执行 |",
                "|---|---|---|---|---|---|",
            ]
        )
        for k, t in values["tasks"].items():
            ref = t["reference"]
            expected = _line(ref["changed"]) if ref["changed"] else align.KINDS[ref["kind"]]
            lines.append(
                f"| {k} | {expected} | {_line(ref['choices'])} | {_line(t['focus'])} | {_line(t['runs']['direct'])} | {_line(t['runs']['causal'])} |"
            )
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="check previously recorded results without rewriting"
    )
    parser.add_argument(
        "--roots",
        type=Path,
        nargs="+",
        help="recompute original/fixed statement alignment from local Git",
    )
    args = parser.parse_args()
    roots = {p.name.removesuffix(".git"): p for p in args.roots or ()}
    if not args.check and not roots:
        parser.error("creating results requires the frozen local checkouts")
    if len(roots) != len(args.roots or ()):
        parser.error("ambiguous checkouts")
    dest = EV / "alignment.json"
    doc = EV / "alignment.md"
    saved = align.study.read(dest) if args.check else None
    result = align.analysis(roots, saved)
    text = markdown(result)
    if args.check:
        same(result, saved)
        require(text.encode() == doc.read_bytes(), "alignment page drift")
    else:
        save_new(dest, result)
        with doc.open("x", encoding="utf-8") as f:
            f.write(text)
    print(align.study.fingerprint(result))


if __name__ == "__main__":
    main()
