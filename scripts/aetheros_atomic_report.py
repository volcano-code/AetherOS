#!/usr/bin/env python3
"""Build a self-contained, script-free evidence page from verified development receipts."""

from html import escape
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import atomic_score as score  # noqa: E402

TITLES = """迭代器的笛卡尔积索引
负索引下界
固定位宽的前导零
字节串分块
仅限关键字参数的默认值
流式分块长度
混合路径分隔符
导出变量名的首字母
空输入的区间划分
回调提前结束
相对时间的月份偏好
重复迭代器的索引
浮点数的复数形式
集合元素重映射
进度条的剩余时间
多个长选项的顺序
隐藏选项值后的帮助文本
本地版本号的大小写
命令行补全与位置参数
时区偏移量和时间戳
切分上限与空分组
变量插值的优先级
变长位置参数的解包
仅有注释的配置行""".splitlines()

LABELS = {
    "public_pass": "公开输入通过",
    "failed": "结果不符",
    "no_location": "未选择函数",
    "rejected": "未执行",
    "wrong_location": "入口偏差",
    "hidden_failed": "保留输入失败",
    "passed": "保留输入通过",
    "inconclusive": "执行未确认",
    "peer_passed": "辅助函数通过",
    "peer_failed": "辅助函数失败",
    "compile_error": "编译失败",
    "unknown_attribute": "未知属性",
    "unknown_name": "未知变量",
    "output_truncated": "输出截断",
    "protected_effect": "受保护操作",
    "new_call": "新增调用",
    "unchanged": "无行为变化",
    "function_contract": "函数声明或文档变化",
    "duplicate_ast": "重复修改",
    "new_iteration": "新增迭代超限",
    "wrong_result": "结果不符",
}


def label(name):
    return escape(LABELS.get(name, name))


def transcript(rows):
    blocks = []
    for n, row in enumerate(rows, 1):
        turn = row["turn"]
        raw = turn["response"]
        if turn["finish"] == "stop":
            try:
                raw = json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
            except ValueError:
                pass
        text = escape(raw)
        why = label(row.get("error") or row["status"])
        blocks.append(
            f"<p>第 {n} 次 · {why} · {turn['usage']['total_tokens']} token · {turn['elapsed_ms'] / 1000:.1f} 秒</p><pre>{text}</pre>"
        )
    return "".join(blocks) or "<p>没有可用入口，未发出模型请求。</p>"


def panel(header, result, rows):
    return f"<section><h3>{header} · {label(result['status'])}</h3>{transcript(rows)}</section>"


def line(key, title, ticket, ref, arms):
    tags = []
    if ref["accepted"]:
        accepted = '<span class="ok">可表达</span>'
    else:
        tags.append("blocked")
        accepted = '<span class="warn">' + label(ref["error"]) + "</span>"
    counts = []
    panels = []
    for name, batch, report in arms:
        item = report["tasks"][key]
        rows = batch["records"][key]["attempts"]
        if item["executed"]:
            tags.append("ran")
        if not rows:
            tags.append("missing")
        if item["observed_pass"]:
            tags.append("public")
        marker = "ok" if item["executed"] else ""
        n = f"{item['executed']}/{len(rows)}" if rows else "—"
        counts.append(f'<span class="{marker}">{n}</span>')
        panels.append(panel(name, item, rows))
    return f"""<details class="{" ".join(sorted(set(tags)))}">
<summary><b>{key}</b><span>{title}<small>{escape(ticket["repo"])}</small></span>{accepted}{"".join(counts)}</summary>
<article><p lang="en">{escape(ticket["issue"])}</p><div class="pair">{"".join(panels)}</div></article></details>"""


def card(title, count, total, note):
    pct = count / total * 100
    return f'<section><h2>{title}</h2><strong>{pct:.1f}%</strong>　{count}/{total}<meter min="0" max="{total}" value="{count}"></meter><small>{note}</small></section>'


def load(experiment, name):
    batch = score.read(experiment.EV / "frozen.json")
    report = score.read(experiment.EV / "report.json")
    score.verify(batch, report, experiment)
    return name, batch, report


def render():
    arms = [load(score.study, "完整编辑"), load(score.focus_study, "短编辑")]
    data, _ = score.study.inputs()
    ref = score.read(score.EV / "reference.json")
    cards = [
        card(
            "参考修复可表达率",
            ref["accepted"],
            len(ref["tasks"]),
            "已知函数与上游改法 · 原编辑器 2/24",
        )
    ]
    for name, _, report in arms:
        t = report["totals"]
        note = f"涉及 {t['tasks_executed']} 题 · 原入口保留输入通过 {t['passed']}/24"
        cards.append(card(name + "执行率", t["executed"], t["attempts"], note))
    lines = [
        line(k, title, ticket, ref["tasks"][k], arms)
        for (k, ticket), title in zip(data["tickets"].items(), TITLES, strict=True)
    ]
    filters = "".join(
        f'<label><input name="scope" type="radio" id="{key}" {"checked" if key == "all" else ""}>{title}</label>'
        for key, title in [
            ("all", "全部 24 题"),
            ("ran", "有执行记录"),
            ("public", "有公开通过"),
            ("blocked", "参考修复被拦截"),
            ("missing", "无入口"),
        ]
    )
    return (
        (Path(__file__).with_name("atomic_report.html"))
        .read_text()
        .replace("{{cards}}", "".join(cards))
        .replace("{{filters}}", filters)
        .replace("{{tasks}}", "\n".join(lines))
    )


if __name__ == "__main__":
    (score.EV / "report.html").write_text(render(), encoding="utf-8")
