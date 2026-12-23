"""Export verified R4-10 observations to one offline, read-only HTML report."""
import argparse
from base64 import b64encode
from collections import Counter
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SOURCES = {"edit": "模型首编", "correct": "模型纠错", "operator": "规则辅助"}
STATUS = {
    "passed": "通过", "off_scope": "超出范围", "invalid": "编辑无效", "public_failed": "公开测试失败",
    "stopped": "已停止", "regression_failed": "回归失败", "native_failed": "原生测试失败",
    "independent_failed": "独立判题失败", "recheck_failed": "复验不一致", "apply_failed": "应用失败",
    "interrupted": "运行中断",
}
REASONS = {
    "driver_exit_143": "运行进程退出（143）",
    "off_scope": "选中函数不在可修改文件内", "no_matches": "未检索到候选函数",
    "public_pass": "公开测试通过", "regression": "破坏了原本正确的样例", "no_effect": "输出未变化",
    "wrong_behavior": "输出与预期不符", "partial": "仅修复部分样例", "abstained": "模型放弃编辑",
    "compile_error": "代码无法编译", "invalid_reply": "结构化回复校验失败", "output_truncated": "回复被截断",
    "duplicate_ast": "与已执行的语法树重复", "invalid_code": "编辑代码格式不符",
    "overlap": "编辑区间重叠", "line_range": "行号越界", "undefined_name": "引用了未定义名称",
    "unbound_local": "局部变量尚未绑定", "outside_function": "修改超出函数", "new_call": "新增了不允许的调用",
    "protected_effect": "改变了受保护操作", "unknown_attribute": "访问了不允许的属性",
    "incomplete_function": "函数片段不完整", "no_editable_body": "没有可修改的函数体",
    "change_count": "修改数量不符", "excessive_change": "改动过多", "diff_limit": "补丁超出限制",
    "new_iteration": "新增了循环", "docstring_changed": "文档字符串被修改",
    "unknown_or_shadowed_name": "名称未知或遮蔽了已有变量", "anchor_not_found": "未找到原文锚点",
    "ambiguous_anchor": "原文锚点不唯一", "unchanged": "语法树没有变化",
}


def text(value):
    # Show selected public text only. Never serialize a receipt, path or model envelope.
    raw = str(value)
    if re.search(r"(?i)(?:/(?:home|users|private|root|tmp|var|mnt|opt)/|[a-z]:\\|"
                 r"sk-[\w-]{16,}|bearer\s+\S+|(?:api[_-]?key|password|secret)[\"']?\s*[:=])", raw):
        return "（已隐藏本机或敏感信息）"
    return escape(raw)


def seconds(ms):
    return f"{ms/1000:,.3f} 秒"


def public(run):
    failures = []
    for i, example in enumerate(run["examples"], 1):
        if example["passed"]:
            continue
        failures.append(
            f'<li>样例 {i}<code>{text(example["input"])}</code>'
            f'<div>实际 <code class="miss">{text(example["actual"])}</code>'
            f'预期 <code class="ok">{text(example["expected"])}</code></div></li>')
    head = f'公开样例 {run["matched"]}/{run["total"]}'
    return head + ('<ul>' + "".join(failures) + '</ul>' if failures else " 全部通过")


def reply(event):
    turn = event["turn"]
    if turn["finish"] != "stop":
        return {}
    try:
        data = json.loads(turn["response"])
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def operation(attempt, answer):
    changes = attempt["operation"]
    parts = []
    if attempt["origin"] == "operator":
        parts.append(f'<p>规则 <code>{text(changes["rule"])}</code></p>')
        if "line" in changes:
            parts.append(f'<pre>L{text(changes["line"])}  {text(changes["value"])}</pre>')
        changes = changes.get("changes")
    elif answer:
        if "bad_row" in answer:
            parts.append(f'<p>引用上次执行的失败样例 {text(answer["bad_row"])}</p>')
        if "cause" in answer:
            parts.append(f'<p>模型判断　{text(answer["cause"])}</p>')
        if changes is None and attempt["reason"] != "invalid_reply":
            changes = answer.get("changes")
            for pair in answer.get("edits", []):
                if isinstance(pair, dict) and pair.keys() == {"find", "replace"}:
                    parts.append(f'<pre>原文　{text(pair["find"])}\n替换　{text(pair["replace"])}</pre>')
    for change in changes or []:
        line = text(change["at"])
        if change["at"] != change["end"]:
            line += "–" + text(change["end"])
        parts.append(f'<pre>L{line}　{text(change["new"])}</pre>')
    return "".join(parts)


def trace(row):
    attempts = row["decision"]["attempts"]
    probes = [e["public"] for e in row["events"] if e["stage"] == "probe"]
    replies = {e["stage"]: reply(e) for e in row["events"] if e["stage"] in ("edit", "correct")}
    parts = []
    for i, a in enumerate(attempts, 1):
        origin, reason, num = a["origin"], a["reason"], a["probe"]
        run = public(probes[num-1]) if num is not None else "未进入公开测试"
        body = operation(a, replies.get(origin))
        opened = " open" if i == len(attempts) else ""
        parts.append(f'<details{opened}><summary>{i}　{SOURCES[origin]} · {text(REASONS.get(reason, reason))}'
                     f'</summary><div class="body">{body}{run}</div></details>')
    if row["decision"]["reason"] == "abstained":
        action = "correct" if "correct" in replies else "edit"
        parts.append(f'<p>{SOURCES[action]}阶段主动停止。{text(replies.get(action, {}).get("cause", ""))}</p>')
    if row.get("pending"):
        action = SOURCES[row["pending"]["stage"]]
        parts.append(f'<p>{action}请求已发出，未收到回执。此题计入分母，未通过。</p>')
    return "".join(parts) or "<p>未形成编辑候选。</p>"


def verdict(grade):
    if not grade:
        return "<p>没有通过公开样例的候选，未进入独立判题。</p>"
    lines = []
    for name, phase in (("封存后初测", "after"), ("干净复验", "clean")):
        cells = "".join(f'<td>{r["matched"]}/{r["total"]}</td>' for r in grade[phase])
        lines.append(f'<tr><th>{name}</th>' + (cells or '<td colspan="2">未执行</td>') + "</tr>")
    return ('<table><thead><tr><th>阶段</th><th>回归</th><th>独立检查</th></tr></thead><tbody>'
            + "".join(lines) + "</tbody></table>")


def mark(value):
    if value is None:
        return '<span class="skip" aria-label="未执行">—</span>'
    if value:
        return '<span class="ok" aria-label="通过">✓</span>'
    return '<span class="miss" aria-label="未通过">×</span>'


def item(spec, parent, row, stats, grade, transfer):
    key = text(stats["case"])
    repo = text(spec["repository"])
    symbol = text(stats["selected"] or "未选中函数")
    passed = stats["status"] == "passed"
    interrupted = stats["status"] == "interrupted"
    bound = "≥ " if interrupted else ""
    origin = stats["source"]
    result = SOURCES[origin] if passed else STATUS.get(stats["status"], stats["status"])
    reason = stats["reason"]
    if grade:
        result = SOURCES[origin] + " · " + STATUS.get(stats["status"], stats["status"])
    else:
        result += " · " + REASONS.get(reason, reason)
    color = "ok" if passed else "miss"
    marks = "".join((mark(stats["located"]), mark(bool(grade) if stats["public_runs"] else None),
                     mark(all(r["matched"] == r["total"] for r in grade["after"]) if grade else None),
                     mark(passed if grade and grade["clean"] else None)))
    outcome = origin if passed else "interrupted" if interrupted else "failed"
    button = (f'<button class="select" type="button" data-repo="{repo}" data-result="{text(outcome)}" '
              f'aria-controls="{key}" aria-pressed="false"><span>{key}</span>'
              f'<span class="what">{repo.split("/")[-1]}<small>{symbol}</small></span>{marks}</button>')
    prep = (("父版轨迹采集", seconds(stats["tracing_ms"])) if transfer
            else ("检索编码", seconds(stats["encoding_ms"])))
    evidence = ""
    if transfer:
        evidence = "<p>定位采用" + ("公开父版执行轨迹与静态检索" if stats["used_trace"] else "静态检索") + "。</p>"
        if stats["used_trace"] and row["decision"].get("paths"):
            lines = "".join(f'<li>公开样例 {i} · {"通过" if example["passed"] else "失败"}'
                            f'<code>{text(", ".join(map(str, path)) or "未经过")}</code></li>'
                            for i, (example, path) in enumerate(
                                zip(parent["examples"], row["decision"]["paths"], strict=True), 1))
            evidence += f'<details><summary>父版经过的函数行号（去重）</summary><ol>{lines}</ol></details>'
    if interrupted:
        evidence += '<p class="miss">编辑请求的 Token 与耗时未知。下方仅统计已收到的回执，标有 ≥ 的数值均为下界。</p>'
    metrics = [
        ("模型回执", f'{stats["model_calls"]} 次'), ("MCP 操作", f'{stats["mcp_calls"]} 次'),
        ("公开执行", f'{stats["public_runs"]} 次'), ("输入 Token", f'{bound}{stats["prompt_tokens"]:,}'),
        ("输出 Token", f'{bound}{stats["completion_tokens"]:,}'), prep,
        ("轨迹耗时", bound + seconds(stats["generation_ms"])), ("其中模型", bound + seconds(stats["model_ms"])),
        ("其中公开执行", seconds(stats["public_ms"])), ("判题与复验", seconds(stats["grade_ms"])),
    ]
    detail = "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in metrics)
    article = f"""
<article id="{key}" aria-labelledby="{key}-label">
  <div class="heading"><h2 id="{key}-label" tabindex="-1">{key}　{repo}</h2>
    <strong class="{color}">{text(result)}</strong></div>
  <p lang="en">{text(spec['issue'])}</p>
  <p>选中函数 <code>{symbol}</code>　{"定位正确" if stats["located"] else "未命中目标"}</p>
  {evidence}
  <details><summary>父版本的公开反例</summary><div class="body">{public(parent)}</div></details>
  <h3>独立验收</h3>{verdict(grade)}
  <details><summary>成本明细 · {bound}{stats["total_tokens"]:,} Token</summary><dl>{detail}</dl></details>
  <h3>修复轨迹</h3>{trace(row)}
  <button type="button" class="back">返回题目列表</button>
</article>"""
    return button, article


def overview(summary, frozen, transfer, interrupted):
    source = summary["by_source"]
    hits, model = summary["passed"], summary["model_only"]
    target = "已达到" if hits >= 4 else "未达到"
    labels = "".join(f'<span>{label} <b>{source.get(k, 0)}</b></span>' for k, label in SOURCES.items())
    bound = "≥ " if interrupted else ""
    prep = (f'父版轨迹采集 {seconds(summary["tracing_ms"])}' if transfer
            else f'编码 {seconds(summary["encoding_ms"])}')
    timing = (f'累计生成耗时 ≥ {seconds(summary["generation_ms"])}' if interrupted
              else f'各题推理会话累计 {seconds(frozen["generation_ms"])}（含启动与清理）')
    notes = ""
    if transfer:
        notes += (f'<p>补充批单独计分，与主批成绩不可合并。静态检索结合公开父版执行轨迹，'
                  f'其中 {summary["traced"]}/10 题使用轨迹辅助定位。复现只加载一个目标模块及夹具，提供了强文件线索。'
                  f'每题最多两轮模型编辑，另有最多 16 个算子备选。</p>')
    if interrupted:
        notes += (f'<p class="miss">{"、".join(interrupted)} 运行中断，仍计入 10 题分母。'
                  f'{summary["pending_requests"]} 次编辑请求无回执，已记录的 Token 和生成耗时为下界。</p>')
    return f"""
<section aria-label="冻结批次结果" class="score">
  <div class="rate"><strong>{hits} / 10</strong><span>{target}目标 4 / 10（40%）</span></div>
  <div><div class="lanes">{labels}</div>
  <p>仅模型通过 {model}/10。总成绩包含规则辅助，每题只按最终补丁来源计一次。</p></div>
</section>
{notes}
<p>定位命中 {summary["located"]} 题，进入公开执行 {summary["executed"]} 题，送交判题 {summary["graded"]} 题。
有 {summary["executed_feedback"]} 题在执行失败后向模型反馈，最终通过 {summary["recovered_after_execution"]} 题。</p>
<details><summary>全批次成本 · 收到 {summary["model_calls"]} 次本地推理回执 · <span>{bound}{summary["total_tokens"]:,} Token</span></summary>
  <p>输入 {bound}{summary["prompt_tokens"]:,}，输出 {bound}{summary["completion_tokens"]:,}。
  {prep}，{timing}，
  判题和复验 {seconds(summary["grade_ms"])}。生成包含模型与公开测试时间。付费调用 {summary["paid_calls"]} 次。</p>
</details>"""


STYLE = """
:root{--ink:#152846;--muted:#526780;--blue:#2857c3;--slate:#d6dfeb;--mist:#f3f7fd;
  font:15px/1.65 "Segoe UI","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif;
  color:var(--ink);font-variant-numeric:tabular-nums}
*{box-sizing:border-box}
[hidden]{display:none!important}
body,h1,h2,h3,p,dl,dd{margin:0}
main,header>div{max-width:1340px;padding:0 clamp(14px,4vw,54px);margin:auto}
header{background:var(--ink);color:white}
header>div,.heading,.lanes,.score,.rate{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
header>div{min-height:60px;font-size:19px}
header small{font-size:14px;color:#a4ecda;margin-left:auto}
main{padding-block:24px;overflow-wrap:anywhere}
h1{font-size:clamp(23px,2.1vw,31px);letter-spacing:-.025em}
h2{font-size:18px}
h3{font-size:16px;margin:16px 0 5px}
p{font-size:14px;color:var(--muted);margin:7px 0}
.heading{justify-content:space-between}
.score{margin:14px 0;padding:18px clamp(15px,2.3vw,36px);border-radius:10px;background:#19385f;
  color:white;gap:12px clamp(16px,3vw,42px)}
.score p{color:#dce7ff;margin:1px 0 0}
.rate{line-height:1.3;color:#a4ecda;flex-direction:column;align-items:baseline;font-size:14px}
.rate strong{font-size:32px;color:white;white-space:nowrap}
.lanes{gap:0 23px;font-size:15px}
.lanes b{color:#a4ecda;font-size:21px;margin-left:3px}
button,select{font:inherit;color:inherit;cursor:pointer;background:white;border:1px solid var(--slate);border-radius:6px;padding:7px}
button:hover,select:hover{background:var(--mist)}
:focus-visible{outline:3px solid var(--blue);outline-offset:2px}
select{width:100%;height:40px}
.filters{margin:13px 0;display:grid;gap:10px;grid-template-columns:minmax(0,1.45fr) minmax(0,1fr) auto;align-items:end}
label,.legend,small,dd,dt{font-size:13px;color:var(--muted)}
.filters label{min-width:0}
.filters button{height:40px;min-width:52px;font-size:14px}
.readout{display:grid;grid-template-columns:minmax(374px,39%) minmax(0,1fr);gap:clamp(24px,3vw,50px);margin-top:24px}
.legend,.select{display:grid;align-items:center;grid-template-columns:44px minmax(0,1fr) repeat(4,42px);
  width:100%;text-align:center;padding:7px 2px}
.legend{background:var(--mist);border-radius:6px 6px 0 0}
.what{text-align:left;min-width:0}
.select,.select small{white-space:nowrap}
.select small{display:block;overflow:hidden;text-overflow:ellipsis}
.select{border:0;border-bottom:1px solid var(--slate);border-radius:0;font-size:14px;line-height:1.55}
.select[aria-pressed=true]{color:var(--blue);background:#ebf2ff;box-shadow:inset 3px 0 var(--blue)}
.select .ok,.select .miss,.select .skip{font-size:17px;font-weight:700}
.ok{color:#086453}
.miss{color:#a3373f}
.skip{color:#7588a3}
article{border-top:3px solid var(--blue);padding-top:13px}
article .heading strong{font-size:14px}
article p{color:#324663}
details{border-bottom:1px solid var(--slate);padding:7px 0}
summary span{white-space:nowrap}
summary{font-weight:600;color:var(--blue);cursor:pointer;font-size:14px}
.body{padding:6px 8px 8px 17px;font-size:14px}
code,pre{font:14px/1.5 ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:plaintext}
code{background:var(--mist);padding:2px 5px}
pre{background:var(--mist);padding:8px;line-height:1.5}
li{margin-top:6px}li>div{margin-top:4px}
ul{padding:0;list-style:none;margin:0}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(175px,100%),1fr));gap:6px 18px;margin:10px 0}
dl>div{display:flex;justify-content:space-between}
dd{color:var(--ink)}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px}
th,td{padding:4px 8px}
tbody th{font-weight:400}
thead{background:var(--mist)}
tbody tr{border-bottom:1px solid var(--slate)}
.back{display:none}
footer{margin-top:20px;font-size:13px;color:var(--muted)}
@media(max-width:860px){
.readout{display:block}.back{display:block;margin:16px 0}
article{margin-top:20px;scroll-margin-top:10px}
.legend,.select{grid-template-columns:39px minmax(0,1fr) repeat(4,39px)}
.score{padding:12px 14px}.rate{flex-direction:row;align-items:center;gap:12px}
.lanes{gap:0 14px;font-size:14px}.lanes b{font-size:17px}
}
@media(max-width:465px){
.legend,.select{grid-template-columns:35px minmax(0,1fr) repeat(4,33px);font-size:12px}
.what,.select small{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.select small{font-size:12px}.lanes{gap:0 10px;font-size:13px}.lanes b{margin:0;font-size:16px}
}
"""

SCRIPT = """
"use strict";
const get = id => document.getElementById(id);
const all = Array.from(document.querySelectorAll(".select"));
const repo = get("repo"), result = get("result");
function select(button, jump) {
  for (const choice of all) {
    const active = button === choice;
    choice.setAttribute("aria-pressed", String(active));
    get(choice.getAttribute("aria-controls")).hidden = !active;
  }
  if (jump && matchMedia("(max-width: 860px)").matches) {
    const article = get(button.getAttribute("aria-controls"));
    article.querySelector("h2").focus({preventScroll: true});
    article.scrollIntoView({block:"start"});
  }
}
function filter() {
  for (const row of all) {
    const status = row.dataset.result;
    const group = ["failed", "interrupted"].includes(status) ? "failed" : "passed";
    row.hidden = Boolean(repo.value && row.dataset.repo !== repo.value ||
      result.value && ![group, status].includes(result.value));
  }
  const shown = all.filter(b => !b.hidden);
  get("count").textContent = "显示 " + shown.length + " / " + all.length + " 题";
  get("empty").hidden = shown.length > 0;
  select(shown.find(b => b.getAttribute("aria-pressed") === "true") || shown[0], false);
}
for (const button of all) button.onclick = () => select(button, true);
for (const back of document.querySelectorAll(".back")) {
  back.onclick = () => {
    document.querySelector('.select[aria-pressed="true"]').focus({preventScroll:true});
    get("picker").scrollIntoView({block:"start"});
  };
}
repo.onchange = result.onchange = filter;
get("reset").onclick = () => {repo.value = result.value = ""; filter(); repo.focus();};
filter();
"""


def pin(value):
    return "'sha256-" + b64encode(sha256(value.encode()).digest()).decode() + "'"


def render(catalog, plan, frozen, report, *, transfer=False):
    prefix = "U" if transfer else "T"
    label = "补充批" if transfer else "主批"
    keys = [f"{prefix}{i:02}" for i in range(1, 11)]
    summary = report["summary"]
    interrupted = [r["case"] for r in report["rows"] if r["status"] == "interrupted"]
    success = Counter(r["source"] for r in report["rows"] if r["status"] == "passed")
    if not (catalog["schedule"] == plan["schedule"] == keys and summary["tasks"] == len(keys)
            and success == summary["by_source"] and set(success) <= SOURCES.keys()
            and success.total() == summary["passed"] and summary["target_met"] is (success.total() >= 4)
            and summary["model_only"] == success["edit"] + success["correct"]):
        raise ValueError("inconsistent score or schedule")
    if (summary.get("usage_is_lower_bound", False) is not bool(interrupted)
            or summary.get("pending_requests", 0) != len(interrupted)):
        raise ValueError("inconsistent interrupted requests")
    if transfer and (summary["traced"] != sum(r["used_trace"] for r in report["rows"])
                     or summary["tracing_ms"] != sum(r["tracing_ms"] for r in report["rows"])
                     or summary["encoding_ms"]):
        raise ValueError("inconsistent execution traces")
    cards, rows, repos = [], [], set()
    for key, spec, record, stats, grade in zip(keys, catalog["tasks"], frozen["rows"],
                                               report["rows"], report["grades"], strict=True):
        if not (spec["key"] == stats["case"] == record["case"] == key
                and spec["repository"] == stats["repository"]):
            raise ValueError("unexpected task")
        parent = catalog["controls"][key]["public"]["parent"]
        if (key in interrupted) != bool(record.get("pending")) or (key in interrupted and grade):
            raise ValueError("inconsistent interrupted case")
        button, detail = item(spec, parent, record, stats, grade, transfer)
        repos.add(spec["repository"])
        rows.append(button)
        cards.append(detail)
    options = "".join(f'<option>{text(r)}</option>' for r in sorted(repos))
    pending = '<option value="interrupted">运行中断</option>' if interrupted else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'none'; style-src {pin(STYLE)}; script-src {pin(SCRIPT)}">
<title>AetherOS · R4-10 独立修复评测 · {label}</title>
<style>{STYLE}</style>
</head>
<body>
<header><div>
<svg width="32" height="32" viewBox="0 0 36 36" aria-hidden="true">
<path fill="#8ee2ce" d="M2 30 16 4h5L7 30zm9 0 11-20 12 20h-6l-6-11-6 11z"/>
<circle cx="22" cy="28" r="2.7" fill="#fff"/></svg>
<b>AetherOS</b><small>R4-10 · {label} · 离线只读</small>
</div></header>
<main>
<h1>十道开源缺陷的独立修复评测 · {label}</h1>
{overview(summary, frozen, transfer, interrupted)}
<div class="readout">
<section id="picker" aria-label="逐题结果">
<div class="heading"><h2>逐题结果</h2><small id="count" role="status"></small></div>
<div class="filters">
<label>仓库<select id="repo"><option value="">全部仓库</option>{options}</select></label>
<label>结果<select id="result"><option value="">全部结果</option>
<option value="passed">已通过</option><option value="failed">未通过</option>{pending}
<option value="edit">首编通过</option><option value="correct">纠错通过</option>
<option value="operator">规则通过</option></select></label><button type="button" id="reset">重置</button>
</div>
<div class="legend"><span>题号</span><span class="what">仓库与函数</span><span>定位</span>
<span>公开</span><span>判题</span><span>复验</span></div>
{''.join(rows)}
<p id="empty" hidden>没有符合条件的任务。请调整筛选条件。</p>
<p>✓ 通过　× 未通过　— 未执行。筛选不改变全批次统计。</p>
</section>
<div id="cases">{''.join(cards)}</div>
</div>
<footer>每题仅运行一次。首个通过公开样例的候选在封存后接受回归和独立检查，两组均通过才进入干净复验。
模型纠错包含结构检查被拒后的修改和收到执行反例后的修改。模型判断为推理记录，修复成败以执行结果为准。</footer>
</main>
<script>{SCRIPT}</script>
</body></html>
"""


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--output", type=Path, required=True, help="new HTML file")
    cli.add_argument("--transfer", action="store_true", help="export the separate U01–U10 transfer cohort")
    args = cli.parse_args(argv)
    try:
        if args.transfer:
            from aetheros.history.path_recount import checked as transfer_checked
            page = render(*transfer_checked(), transfer=True)
        else:
            from aetheros.history import ten_recount
            page = render(*ten_recount.checked())
        with args.output.open("xb") as stream:
            stream.write(page.encode("utf-8"))
    except (OSError, KeyError, ValueError, IndexError, TypeError):
        cli.error("cannot verify the evidence or create a new report file")


if __name__ == "__main__":
    main()
