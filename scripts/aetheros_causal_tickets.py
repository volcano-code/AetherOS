#!/usr/bin/env python3
"""Build a self-contained comparison of the two paths on the registered ordinary tickets."""

import argparse
from html import escape
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_causal_direct_score as score  # noqa: E402
from scripts.aetheros_causal_report import checksum  # noqa: E402

TITLES = {
    "F01": "平台名称里的空格",
    "F02": "把标题式大小写用到每个词",
    "F03": "错误提示中的引号和换行",
    "F04": "次版本号为两位数时多出下划线",
    "F05": "关键字参数的显示顺序",
    "F06": "Intel 平台缺少兼容格式",
}
# Reviewer notes refer only to the sealed cohort. They never enter a ticket.
NOTES = {
    "F01": "模型首稿把所有空格替换为下划线，连续空格也能正确处理。原始上游测试缺少 pretend。另在副本中仅移除四项测试都不用的导入，父版通过 1/4，模型补丁与上游版各通过 4/4。补测单列。",
    "F02": "前两次修改都落在小写分支。输入 Good Morning 时，这些修改没有让 early bird 变成 Early Bird。后续两份候选在执行前被拒绝。",
    "F03": "第一轮误把普通字符串拆成单个字符，原本正确的 --raw 也出错了。第二轮产生相同的结果，第三轮仍未修好引号与转义。",
    "F04": "检索找到了正确文件，但八个候选里没有负责拼接版本号的函数。两条路径都在编辑前停止。",
    "F05": "八个候选里有六个是需要对象实例的方法。它们不能用这份普通问题单直接调用。实际要改的函数没有进入这八个位置。",
    "F06": "最后一轮识别出 Intel 需要兼容格式，却把它加入生成 universal2 的条件。问题单要求的是另一个分支生成的 universal。",
}
MODES = {"adaptive": "模型与规则", "rules": "纯规则"}
STATUS = {
    "passed": "包内通过",
    "not_reproduced": "未复现",
    "ambiguous": "位置不唯一",
    "interrupted": "中断",
    "wrong_location": "定位错误",
    "held_failure": "保留未过",
    "public_mismatch": "包内复核未过",
    "no_candidate": "没有候选",
    "no_patch": "未形成补丁",
}

CSS = """
*{box-sizing:border-box}
body{margin:auto;max-width:1100px;padding:clamp(14px,4vw,48px);background:#f3f6f8;color:#142e42;
font:15px/1.65 system-ui,"Microsoft Yahei","Noto Sans CJK SC",sans-serif;font-variant-numeric:tabular-nums}
small,.sub,footer{color:#476075;font-size:14px}
h1,h2,h3,p{margin:0}h1{font-size:clamp(25px,4vw,36px);letter-spacing:.01em;line-height:1.32;margin:9px 0 12px}
h2{font-size:19px;margin:24px 0 12px}h3{font-size:16px}p+p{margin-top:8px}
header>p{max-width:52em}header small,.id{font-size:13px;font-weight:700;color:#14675c;letter-spacing:.06em}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
.top{margin:24px 0 10px;gap:8px}
.top>div{border-radius:9px;padding:19px 22px;background:#143b51;color:#fff}
.top>div+div{background:#224e4c}
.top strong{font-size:36px;font-weight:650;line-height:1.4}
.top small{color:#deeeec;display:block}
.quality{margin:10px 0 27px}
details{border:1px solid #cedae2;border-radius:10px;background:white;margin:10px 0;overflow:hidden}
summary{list-style:none;cursor:pointer;display:grid;grid-template-columns:47px minmax(0,1fr) 135px 135px 20px;
align-items:center;gap:10px;padding:16px 20px}
summary::-webkit-details-marker{display:none}
summary::after{content:"+";font-size:21px;color:#14675c;text-align:center}
details[open]>summary::after{content:"−"}
summary:focus-visible{outline:3px solid #1461bb;outline-offset:-4px}
summary:hover,details[open]>summary{background:#ebf2f6}
summary small{display:block;font-size:13px}
summary>span{font-weight:600;color:#38536a}
.yes{color:#09664c}
article{padding:18px 20px;overflow-wrap:anywhere}
article .pair{margin-top:16px}
section{padding:15px;border:1px solid #d5e1e8;border-radius:8px}
ol{padding-left:20px;line-height:1.6;margin:12px 0}
li{margin-bottom:7px}
code,pre{font:13px/1.6 ui-monospace,"DejaVu Sans Mono",monospace;overflow-wrap:anywhere;white-space:pre-wrap}
pre{background:#142e42;color:#f3fafc;padding:13px;border-radius:7px}
pre .add{color:#8ef4c1}pre .del{color:#ffbeb5}
table{width:100%;text-align:left;table-layout:fixed;border-collapse:collapse;font-size:14px;margin:13px 0}
th,td{padding:7px 8px;vertical-align:top;border-bottom:1px solid #e0e7ee}th:first-child{width:60px}
th{color:#416072}
footer{margin-top:24px;border-top:1px solid #cedae2;padding-top:14px;overflow-wrap:anywhere}
@media(max-width:710px){
 summary{grid-template-columns:1fr 1fr 20px;gap:5px;padding:11px 14px}
 summary .id{grid-column:1/3}summary b{grid-row:2;grid-column:1/4}
 summary>span:not(.id){font-size:14px;grid-row:3}summary::after{grid-column:3;grid-row:1}
 article{padding:12px}article .pair{grid-template-columns:1fr}section{padding:11px}
 .top>div{padding:13px}.top strong{font-size:27px}th,td{padding:5px 3px}th:first-child{width:43px}
}
@media print{body{background:white;padding:0}summary{break-after:avoid}section{break-inside:avoid}}
"""


def value(v):
    return "<code>" + escape(json.dumps(v, ensure_ascii=False)) + "</code>"


def diff(text):
    lines = []
    for line in text.splitlines():
        css = {"+": "add", "-": "del"}.get(line[:1], "")
        lines.append(f'<span class="{css}">{escape(line)}</span>')
    return "<pre>" + "\n".join(lines) + "</pre>"


def path(mode, slot, stats, upstream, n):
    parts = [f"<h3>{MODES[mode]} · {STATUS[stats['status']]}</h3>"]
    if "error" in slot:
        return parts[0] + "<p>执行中断，保留在分母中。</p>"
    summary = slot["summary"]
    parts.append(
        f'<p class="sub">检验 {summary["locations_considered"]} 个位置，执行 {stats["executed"]} 次编辑。'
    )
    if mode == "adaptive":
        parts.append(
            f"本地请求 {stats['requests']} 次，{stats['tokens']:,} token，推理耗时 {stats['elapsed_ms'] / 1000:.2f} 秒。"
        )
    steps = "".join(
        "<li>" + escape(text) + "</li>" for text in score.preview.explain(slot["evidence"])
    )
    parts.append(f"</p><ol>{steps}</ol>")
    if slot["patch"]:
        parts.append(diff(slot["patch"]))
        if stats["located"]:
            origin = {"written": "模型编写", "rule": "规则生成"}[stats["origin"]]
            failed = stats["failed"]
            parts.append(f"<p>{origin}的补丁在原包内通过 {n - len(failed)}/{n} 个输入。")
            if failed:
                parts.append("失败序号为" + "、".join(str(i + 1) for i in failed) + "。")
            if stats["recovered"]:
                parts.append("此前至少有一轮实际执行失败。")
            parts.append("</p>")
        label = {
            "passed": "上游变更测试通过",
            "failed": "上游变更测试失败",
            "unreproduced": "上游变更测试未复现",
            "dependency_missing": "原始上游测试缺少依赖",
            "no_changed_tests": "没有相应的上游变更测试",
        }.get(upstream, "上游变更测试未取得完整结论")
        parts.append(f'<p class="sub">{label}。</p>')
    return "".join(parts)


def ticket(key, task, ctrl, entry, stats, upstream):
    name = escape(task["repo"].split("/")[1])
    parts = [
        f'<details id="{key}"><summary><span class="id">{key}</span>',
        f"<b>{TITLES[key]}<small>{name}</small></b>",
    ]
    for mode, label in MODES.items():
        status = stats["arms"][mode]["status"]
        css = "yes" if status == "passed" else ""
        parts.append(f'<span class="{css}"><small>{label}</small>{STATUS[status]}</span>')
    parts.append(
        f'</summary><article><p>{escape(NOTES[key])}</p><p lang="en" class="sub">{escape(ctrl["issue"])}</p>'
    )
    address = task["path"] + " · " + task["symbol"] + " · " + str(task["lines"][0])
    parts.append(f'<p class="sub">评分时核对的目标　<code>{escape(address)}</code></p>')
    parts.append('<div class="pair">')
    for mode in MODES:
        body = path(mode, entry["arms"][mode], stats["arms"][mode], upstream[mode], stats["inputs"])
        parts.append(f"<section>{body}</section>")
    parts.append("</div><h2>调用记录</h2><p>前四项随问题单公开。后续项仅在整批封存后用于评分。</p>")
    parts.append(
        "<table><thead><tr><th>序号</th><th>输入参数</th><th>父版结果</th><th>预期结果</th></tr></thead><tbody>"
    )
    for i, args in enumerate(ctrl["rows"]):
        label = "公开" if i < 4 else "保留"
        outputs = [v[1] if v[0] == "value" else v for v in (ctrl["before"][i], ctrl["after"][i])]
        cells = "".join(f"<td>{value(v)}</td>" for v in (args, *outputs))
        parts.append(f'<tr><th scope="row">{i + 1}<br>{label}</th>{cells}</tr>')
    parts.append(
        f'</tbody></table><p class="sub">父版 <code>{escape(task["parent"])}</code><br>上游 <code>{escape(task["fixed"])}</code></p>'
    )
    return "".join(parts) + "</article></details>"


def build(answer, batch, report):
    totals = report["totals"]
    count = len(answer["tasks"])
    public = sum(len(ctrl["public"]) for ctrl in answer["controls"].values())
    held = sum(len(ctrl["hidden"]) for ctrl in answer["controls"].values())
    parts = [
        f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src {checksum(CSS)}; base-uri 'none'; form-action 'none'">
<title>AetherOS · 从问题单到补丁</title><style>{CSS}</style></head>
<body><main><header><small>AetherOS　/　R5-03.6　/　独立验证 D</small>
<h1>从问题单到补丁</h1>
<p>同一份问题描述和四个公开样例，两条路径各自到本地仓库定位并修改代码。正确定位后，首份通过公开样例的补丁还要在原包内通过全部保留输入，才算修好。</p>
</header><div class="pair top">"""
    ]
    for mode, title in MODES.items():
        series = totals[mode]
        parts.append(f"<div><h3>{title}</h3><strong>{series['passed']} / {count}</strong> 题修好")
        parts.append(
            f"<small>定位 {series['located']} 题 · 提案 {series['submitted']} 题</small></div>"
        )
    series = totals["adaptive"]
    calls = series["measured"]
    parts.append(f"""</div><p class="quality">模型共收到 {calls["requests"]} 次请求，生成的编辑有 {calls["executed"]} 次实际运行。唯一通过的补丁来自模型首稿。执行失败后再修好的题目为 {series["recovered"]} 道。</p>
<h2>逐题比较</h2><p class="sub">共 {public} 个公开输入和 {held} 个保留输入。展开任意题目可查看执行过程、实际补丁和调用结果。</p>""")
    for key, t in answer["tasks"].items():
        parts.append(
            ticket(
                key,
                t,
                answer["controls"][key],
                batch["records"][key],
                report["tasks"][key],
                report["upstream"]["tasks"][key],
            )
        )
    parts.append(f"""<footer><p>使用本机 Qwen3 8B 和 BGE-M3，全程离线。每题每条路径只运行一次。
这些问题单由研究者根据真实历史改动编写，适用于可直接接受 JSON 参数的函数。样本较少，单独报告。没有真人试用，也没有向上游应用补丁。</p>
<p>整批封存摘要　<code>{batch["seal"]}</code></p></footer></main></body></html>""")
    return "\n".join(parts) + "\n"


def render():
    data, plan, batch = score.sealed()
    answer, raw, saved = (
        score.read(score.EV / (k + ".json")) for k in ("controls", "receipts", "report")
    )
    verified = score.report(data, plan, batch, answer, raw)
    score.same(verified, saved)
    from scripts import aetheros_causal_tag_tests as extra

    checks = score.read(extra.FILE)
    score.same(score.fingerprint(checks), extra.SEAL)
    score.same(extra.check(checks), "passed")
    score.same([verified["adaptive_only"], verified["rules_only"]], [["F01"], []])
    return build(answer, batch, verified)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    out = score.EV / "report.html"
    raw = render().encode()
    if args.check:
        score.require(raw == out.read_bytes(), "comparison page changed")
    else:
        out.write_bytes(raw)


if __name__ == "__main__":
    main()
