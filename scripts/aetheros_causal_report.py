#!/usr/bin/env python3
"""Rebuild or byte-check both offline views of the sealed R5-03 results."""

import argparse
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.history import causal_report as report  # noqa: E402
from aetheros.history.admission import require  # noqa: E402

STATIC = ROOT / "aetheros/approvals/static"
EV = ROOT / "docs/evidence/r5-03"
NAMES = {"causal": "根因诊断", "direct": "直接编辑", "reliable": "R5-02.1"}
PAGE = """
*{box-sizing:border-box}
html{background:#f4f7fa}
body{margin:0 auto; padding:clamp(8px,3vw,36px); max-width:1110px;
font:15px/1.6 system-ui,"PingFang SC","Microsoft Yahei","Noto Sans CJK SC",sans-serif}
main{background:white; border:1px solid #d8e1ea; border-radius:14px; padding:clamp(14px,4vw,46px)}
@media print{body,main{margin:0; padding:0; border:none}.cr-row,.cr-card{break-inside:avoid}}
"""


def checksum(value):
    return "'sha256-" + b64encode(sha256(value.encode()).digest()).decode() + "'"


def render(data):
    local = "local" in data
    if local:
        require(set(data) == {"local"}, "do not mix local and public examples")
    title = "AetherOS · 本地修复轨迹" if local else "AetherOS · R5-03 自主修复评测"
    fallback = "请在启用 JavaScript 的本地浏览器中打开。"
    if not local:
        fallback += "也可以直接阅读同目录下的 cases.md。"
    css = PAGE + (STATIC / "causal.css").read_text(encoding="utf-8")
    source = (STATIC / "causal.js").read_text(encoding="utf-8")
    require(source.count("export function mountCausal(") == 1, "unexpected component")
    js = source.replace("export function mountCausal(", "function mountCausal(")
    content = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # Parse as data. Keep names such as __proto__ as ordinary property names.
    payload = "JSON.parse(" + json.dumps(content, ensure_ascii=True) + ")" if local else content
    js += "\nmountCausal(document.querySelector('main')," + payload.replace("<", "\\u003c") + ");\n"
    require(
        "</script" not in js.lower() and "</style" not in css.lower(), "invalid inline resource"
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src {checksum(css)}; script-src {checksum(js)}; base-uri 'none'; form-action 'none'">
<title>{title}</title>
<style>{css}</style>
</head>
<body><main><p>{fallback}</p></main>
<script>{js}</script></body>
</html>
"""


def _ratio(a, b):
    return f"{a}/{b}（{a / b:.1%}）" if b else "—"


def _summary(name, stats):
    pct = _ratio(stats["passed"], stats["tasks"])
    edits = _ratio(stats["executions"], stats["edits"])
    return (
        f"| {NAMES[name]} | {pct} | {stats['public']} | {edits} | {stats['coverage']} | "
        f"{stats['corrected_hidden']} | {stats['both_checks']} | {stats['requests']} | {stats['tokens']:,} | "
        f"{stats['model_ms'] / 1000:,.1f} |"
    )


def _story(arm):
    parts = []
    for e in arm["events"]:
        error = e["error"]
        if "tool" in e:
            title = "复查" if e["stage"] == "reconsider" else "首诊"
            part = f"{title} {e['at']} {report.FAULTS[e['fault']]}（{report.TOOLS[e['tool']]}）"
            if error:
                part += f" {report.REASONS.get(error, error)}"
        elif "remaining" in e:
            part = report.REASONS.get(error, error) if error else "公开通过"
            if e["remaining"]:
                part += f"（余 {e['remaining']}，新增 {e['broken']}）"
        else:
            part = report.REASONS.get(error, error) or "未执行"
        parts.append(part)
    return " → ".join(parts) if parts else "未请求模型"


def _heading(title, summary):
    return [
        f"## {title}",
        "",
        "| 策略 | 保留通过 | 公开通过 | 编辑执行率 | 至少执行一轮 | 纠错后保留通过 | 保留和上游都通过 | 请求数 | 总 token | 模型秒数 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        *(_summary(n, summary[n]) for n in NAMES),
        "",
    ]


def cases(data):
    groups = data["groups"]
    lines = [
        "# R5-03 逐题复核",
        "",
        "两批已公开的真实历史缺陷，沿用原定位。保留通过要求定位、公开和保留样例全部合格。"
        "保留只描述本次判题的时序。题目已在 R5-02 揭晓，不能据此推断新题表现。详见[冻结协议](protocol.md)。",
        "",
        "编辑执行率按拿到完整执行记录的编辑次数除以编辑请求数计算。诊断另计，但计入总请求、token 与耗时。"
        "纠错要求至少一次真实执行失败后再编辑。上游检查限于随修复变更的测试方法。",
        "",
        *_heading("两组合计", {n: report.totals(groups, n) for n in NAMES}),
    ]
    for scope, g in groups.items():
        summary = g["summary"]
        lines += _heading(data["scopes"][scope], summary)
        for n in ("direct", "reliable"):
            pairs = g["paired"][n]
            gains = "、".join(pairs["causal_only"]) or "无"
            losses = "、".join(pairs["comparison_only"]) or "无"
            lines += [
                f"与{NAMES[n]}比较，双方通过 {len(pairs['both'])} 题，均未通过 {len(pairs['neither'])} 题。"
                f"仅诊断通过的题目为 {gains}。仅对照通过的题目为 {losses}。",
                "",
            ]
        a = summary["causal"]
        lines += [
            f"共 {a['diagnostic_calls']} 次诊断，其中 {a['reconsidered']} 次复查，{a['moved']} 次更换位置。"
            f"共 {a['fallbacks']} 次诊断回退，其中 {a['contradictions']} 次是期望类型矛盾。"
            f"诊断使用 {a['diagnostic_tokens']:,} token，耗时 {a['diagnostic_ms'] / 1000:,.1f} 秒。"
            f"执行失败后再编辑 {a['retries']} 题，随后公开通过 {a['corrected_public']} 题，保留通过 {a['corrected_hidden']} 题。",
            "",
            f"[封存记录]({scope}/frozen.json) · [判分]({scope}/report.json) · [上游检查]({scope}/native.json)",
            "",
        ]
        for row in g["rows"]:
            lines += [
                f"### {data['scopes'][scope]} {row['id']} · {row['repo']} · `{row['target']}`",
                "",
                "| 策略 | 结果 | 执行 / 编辑 | 上游测试 | 总 token | 模型秒数 |",
                "|---|---|---:|---|---:|---:|",
            ]
            for name in NAMES:
                arm = row["arms"][name]
                up = report.NATIVE.get(arm["upstream"], arm["upstream"])
                lines += [
                    f"| {NAMES[name]} | {report.LABELS[arm['status']]} | {arm['executions']}/{arm['edits']} | {up} | {arm['tokens']:,} | {arm['model_ms'] / 1000:.1f} |"
                ]
            caused = row["arms"]["causal"]
            lines += ["", _story(caused) + "。" + caused["note"], ""]
    return "\n".join(lines)


def build(folder, *, check):
    data = report.dashboard()
    outputs = {"report.html": render(data), "cases.md": cases(data)}
    if data.get("retry"):
        from aetheros.history import causal_retry_report

        outputs["retry/cases.md"] = causal_retry_report.markdown(data)
        if data.get("holdout"):
            outputs["holdout/cases.md"] = causal_retry_report.markdown(data, independent=True)
        if data.get("search"):
            outputs["search/cases.md"] = causal_retry_report.markdown(data, expression=True)
        if data.get("transfer"):
            outputs["transfer/cases.md"] = causal_retry_report.markdown(data, extended=True)
    for filename, content in outputs.items():
        dest = folder / filename
        encoded = content.encode()
        if check:
            require(dest.read_bytes() == encoded, f"stale report {filename}")
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(encoded)
        print(filename, sha256(encoded).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without rewriting")
    build(EV, check=parser.parse_args().check)
