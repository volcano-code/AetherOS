#!/usr/bin/env python3
"""Reconstruct readable diffs from public submissions. Never use the fixed snapshot."""

import argparse
import asyncio
from hashlib import sha256
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.history import (  # noqa: E402
    causal_holdout as hold,
    causal_search_study as search,
    causal_transfer as transfer,
    causal_retry_report as retry,
    causal_report as report,
    causal_score as first,
    causal_study as study,
)
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint, hashes  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.workbench.delivery_bundle import _diff  # noqa: E402
from scripts.aetheros_causal_replay import operand_format  # noqa: E402

LABELS = {
    "direct": "直接编辑",
    "causal": "先诊断再编辑",
    "adaptive": retry.EXPRESSION["adaptive"],
    "adaptive_plus": retry.TRANSFER["adaptive_plus"],
    "rules_plus": retry.TRANSFER["rules_plus"],
    **retry.NAMES,
}


def checked_diff(parent, files, arm):
    """Verify both the byte hashes of the patched files and the exact original diff."""
    same(hashes(files), arm["modules"])
    rows = arm["attempts"]
    require(rows and arm["program"] and rows[-1]["status"] == "public_pass", "unsubmitted change")
    diff = _diff(parent, files)
    require(diff and "```" not in diff, "invalid display")
    same(fingerprint(diff), rows[-1]["patch"])
    return diff


def change_list(parent, arms, files, summary):
    same(sorted(files), sorted(n for n, a in arms.items() if a["program"]))
    changes = {}
    for name, arm in arms.items():
        outcome = summary[name]
        same(outcome["public"], bool(arm["program"]))
        if not arm["program"]:
            continue
        diff = checked_diff(parent, files[name], arm)
        origin = retry.ORIGINS[outcome.get("origin", "written")]
        status = report.LABELS[outcome["status"]]
        native = report.NATIVE.get(outcome["upstream"], outcome["upstream"])
        changes.setdefault(diff, []).append(f"| {LABELS[name]} | {origin} | {status} | {native} |")
    return changes


def section(title, data, batch, modules, view, roots):
    lines = [f"## {title}", ""]
    checked = set()
    count = distinct = 0
    for row in view["rows"]:
        key = row["id"]
        record = batch["records"][key]
        ticket = data["tickets"][key]
        same(record["ticket"], fingerprint(ticket))
        files = {n: modules[key, n] for n in record["arms"] if (key, n) in modules}
        checked.update((key, n) for n in files)
        repo = None
        if files:
            repo, _ = study.prior.base.protocol.inputs(roots, ticket)
            same(repo.revision, ticket["parent"])
        variants = change_list(repo.files if repo else {}, record["arms"], files, row["arms"])
        if not variants:
            continue
        count += 1
        distinct += len(variants)
        link = f"https://github.com/{row['repo']}/tree/{repo.revision}"
        lines.extend(
            [
                f"### {title} {key} · {row['repo']} · `{row['target']}`",
                "",
                f"[父版本 {repo.revision[:10]}]({link})",
                "",
                ticket["issue"],
                "",
            ]
        )
        for diff, cases in variants.items():
            # Strip trailing whitespace only for Markdown, after checking the exact bytes.
            lines.extend(
                [
                    "| 策略 | 来源 | 样例判定 | 上游检查 |",
                    "|---|---|---|---|",
                    *cases,
                    "",
                    f"差异摘要 `{fingerprint(diff)}`",
                    "",
                    "```diff",
                    *(s.rstrip() for s in diff.splitlines()),
                    "```",
                    "",
                ]
            )
    same(sorted(checked), sorted(modules))
    lines.insert(
        2, f"{count} 道题有提交，合计 {len(checked)} 份，按同题相同差异合并后展示 {distinct} 份。"
    )
    lines.insert(3, "")
    return lines


async def build(roots):
    views = report.dashboard()
    lines = [
        "# R5-03 公开通过的候选差异",
        "",
        "按独立组、第二轮回归和首轮回归分别展示。每题内容相同的提交合并展示，所有公开通过的提交均在内，包括未通过保留样例或上游检查的提交。",
        "",
        "这些是评测样例，尚未经过维护者审核。上游检查只覆盖随历史修复变更的测试。请勿直接应用到工作目录。每条摘要按归档格式对原始差异的 JSON 字符串计算，表中展示时去除了行末空白。见[许可索引](LICENSES.md)。",
        "",
    ]
    for title, source, label in (
        ("独立组 C", transfer, "transfer"),
        ("独立组 B", search, "search"),
        ("独立组 A", hold, "holdout"),
    ):
        data, plan = source.inputs()
        batch = source.read(source.EV / "frozen.json")
        _, modules = await source.replay(data, plan, batch, roots)
        if source is transfer:
            batch = transfer.validate(data, plan, batch)
            lines.extend(
                [
                    "独立组 C 的两种追加路径沿用各自前三轮已公开通过的提交，同题相同差异只展示一次。",
                    "",
                ]
            )
        lines.extend(section(title, data, batch, modules, views[label], roots))
    for title, source, scorer, label in (
        ("反例纠错", retry.study, retry.score, "retry"),
        ("根因诊断", study, first, "groups"),
    ):
        for g, group in report.SCOPES.items():
            args = source.inputs(g)
            batch = study.read(source.EV / g / "frozen.json")
            _, modules = await scorer.replay(*args, batch, roots)
            lines.extend(section(title + group, args[0], batch, modules, views[label][g], roots))
    return "\n".join(lines).encode()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--roots", nargs="+", required=True, type=Path)
    cli.add_argument("--check", action="store_true")
    cfg = cli.parse_args()
    roots = {p.name.removesuffix(".git"): p for p in cfg.roots}
    require(len(roots) == len(cfg.roots), "duplicate source")
    path = study.EV / "patches.md"
    with operand_format():
        raw = asyncio.run(build(roots))
    if cfg.check:
        require(path.read_bytes() == raw, "stale patches")
    else:
        path.write_bytes(raw)
    print(path.name, sha256(raw).hexdigest())
