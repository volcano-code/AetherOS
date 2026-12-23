"""Export the two verified R4-11 arms as a single offline, read-only HTML file."""
import argparse
from collections import Counter
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_ten_html as ui  # noqa: E402

MODELS = {"q8": "Qwen3 8B", "r32": "DeepSeek-R1 32B"}
PAIRS = {"both": "两组均通过", "q8_only": "仅 Qwen3 通过", "r32_only": "仅 DeepSeek 通过", "neither": "两组均未通过"}
CASES = [f"V{i:02}" for i in range(1, 11)]


def outcome(pair):
    q8, r32 = (pair[arm][1]["status"] == "passed" for arm in MODELS)
    if q8 and r32:
        return "both"
    return "q8_only" if q8 else "r32_only" if r32 else "neither"


def paired(plan, frozen, report):
    """Join only matching observations. Preserve each grade's position in the sealed batch."""
    tasks = {task["key"]: task for task in plan["tasks"]}
    if list(tasks) != CASES or len(plan["tasks"]) != len(CASES):
        raise ValueError("unexpected cohort")
    pairs = {key: {} for key in CASES}
    for record, stats, grade in zip(frozen["rows"], report["rows"], report["grades"], strict=True):
        key, arm = stats["case"], stats["arm"]
        if not (key in pairs and arm in MODELS and arm not in pairs[key]
                and (record["case"], record["arm"]) == (key, arm)
                and tasks[key]["repository"] == stats["repository"]
                and bool(grade) == (stats["source"] in ui.SOURCES)
                and (stats["status"] != "passed" or (grade and grade["clean"]))):
            raise ValueError("unexpected observation")
        pairs[key][arm] = record, stats, grade
    if any(pair.keys() != MODELS.keys() for pair in pairs.values()):
        raise ValueError("incomplete pair")
    summary = report["summary"]
    outcomes = Counter(outcome(pair) for pair in pairs.values())
    if summary["paired"] != {key: outcomes[key] for key in PAIRS}:
        raise ValueError("inconsistent paired outcomes")
    for arm in MODELS:
        totals = summary[arm]
        rows = [pair[arm][1] for pair in pairs.values()]
        wins = Counter(r["source"] for r in rows if r["status"] == "passed")
        if not (totals["tasks"] == len(CASES) and totals["passed"] == wins.total()
                and totals["target_met"] is (wins.total() >= 4)
                and totals["model_only"] == wins["edit"] + wins["correct"]
                and set(totals["by_source"]) <= ui.SOURCES.keys()
                and wins == Counter(totals["by_source"])):
            raise ValueError("inconsistent arm totals")
    return pairs


def score(arm, totals):
    hits = totals["passed"]
    verdict = "已达到" if totals["target_met"] else "未达到"
    model_verdict = "达到" if totals["model_only"] >= 4 else "未达"
    labels = "".join(f'<span>{name} <b>{totals["by_source"].get(k, 0)}</b></span>'
                     for k, name in ui.SOURCES.items())
    return f"""<section class="score" aria-label="{MODELS[arm]}">
<div class="rate"><h2>{MODELS[arm]}</h2><strong>{hits} / 10</strong>
<span>{verdict}目标 4 / 10（40%）</span></div>
<div><div class="lanes">{labels}</div><p>仅模型通过 {totals["model_only"]}/10，{model_verdict} 40%</p></div>
</section>"""


def metrics(summary, pairs):
    def line(label, value):
        cells = "".join(f'<td>{value(summary[arm], arm)}</td>' for arm in MODELS)
        return f'<tr><th scope="row">{label}</th>{cells}</tr>'

    def counts(arm):
        return Counter(a["origin"] for p in pairs.values() for a in p[arm][0]["decision"]["attempts"])

    attempts = {arm: counts(arm) for arm in MODELS}
    lines = [
        line("通过率", lambda s, _: f'{s["passed"] * 10}%'),
        line("轨迹辅助定位", lambda s, _: f'{s["traced"]} 题'),
        line("命中目标函数", lambda s, _: f'{s["located"]} 题'),
        line("执行公开样例", lambda s, _: f'{s["executed"]} 题'),
        line("失败反例反馈给模型", lambda s, _: f'{s["executed_feedback"]} 题'),
        line("反馈后最终通过", lambda s, _: f'{s["recovered_after_execution"]} 题'),
        line("进入独立判题", lambda s, _: f'{s["graded"]} 题'),
    ]
    for k, label in ui.SOURCES.items():
        lines.append(line(label + "尝试", lambda _, arm: f"{attempts[arm][k]} 次"))
    for key, label in (("model_calls", "模型调用"), ("paid_calls", "付费调用"),
                       ("public_runs", "公开测试执行"), ("prompt_tokens", "输入 Token"),
                       ("completion_tokens", "输出 Token"), ("total_tokens", "总 Token")):
        lines.append(line(label, lambda s, _: f"{s[key]:,}"))
    for key, label in (("tracing_ms", "父版轨迹采集"), ("generation_ms", "累计生成耗时"),
                       ("model_ms", "模型推理"), ("public_ms", "公开测试"), ("grade_ms", "判题与复验")):
        lines.append(line(label, lambda s, _: ui.seconds(s[key])))
    names = "".join(f'<th scope="col">{name}</th>' for name in MODELS.values())
    return f"""<details class="totals"><summary>执行与成本对比表 · 查看各环节的题数、尝试次数和耗时</summary>
<table><thead><tr><th scope="col">指标</th>{names}</tr></thead><tbody>{''.join(lines)}</tbody></table>
<p>尝试次数包含结构校验拒绝的候选。反馈后最终通过也可能来自规则辅助。累计生成耗时包含模型推理和公开测试，不能重复相加。</p>
</details>"""


def run_panel(arm, record, stats, grade):
    status, source = stats["status"], stats["source"]
    result = ui.STATUS.get(status, status)
    if source:
        result = ui.SOURCES[source] + " · " + result
    else:
        result += " · " + ui.REASONS.get(stats["reason"], stats["reason"])
    color = "ok" if status == "passed" else "miss"
    evidence = "公开父版执行轨迹辅助" if stats["used_trace"] else "静态检索"
    located = "命中目标" if stats["located"] else "未命中目标"
    feedback = "模型收到公开执行反例" if stats["executed_feedback"] else "未向模型回传执行反例"
    values = [
        ("模型调用", f'{stats["model_calls"]} 次'), ("MCP 操作", f'{stats["mcp_calls"]} 次'),
        ("输入 Token", f'{stats["prompt_tokens"]:,}'), ("输出 Token", f'{stats["completion_tokens"]:,}'),
        ("父版轨迹", ui.seconds(stats["tracing_ms"])), ("模型推理", ui.seconds(stats["model_ms"])),
        ("公开执行", ui.seconds(stats["public_ms"])), ("判题与复验", ui.seconds(stats["grade_ms"])),
    ]
    costs = "".join(f'<div><dt>{label}</dt><dd>{value}</dd></div>' for label, value in values)
    return f"""<section class="arm" aria-label="{MODELS[arm]}">
<h3>{MODELS[arm]}</h3>
<strong class="{color}">{ui.text(result)}</strong>
<p>{evidence} · {located}<code>{ui.text(stats["selected"] or "未选中函数")}</code></p>
<p>{feedback}。公开执行 {stats["public_runs"]} 次。</p>
<details><summary>{stats["total_tokens"]:,} Token · 生成 {ui.seconds(stats["generation_ms"])}</summary>
<dl>{costs}</dl></details>
<h4>独立验收</h4>{ui.verdict(grade)}
<h4>候选与公开执行</h4>{ui.trace(record)}
</section>"""


def task(spec, parent, pair):
    key, repo = spec["key"], ui.text(spec["repository"])
    category = outcome(pair)
    marks = "".join(ui.mark(pair[arm][1]["status"] == "passed") for arm in MODELS)
    symbols = " ".join(ui.text(pair[arm][1]["selected"] or "") for arm in MODELS)
    sources = " ".join(pair[arm][1]["source"] for arm in MODELS if pair[arm][1]["status"] == "passed")
    pick = f"""<button class="select" type="button" data-repo="{repo}" data-pair="{category}"
data-source="{sources}" data-symbols="{symbols}" aria-controls="{key}" aria-pressed="false">
<span>{key}</span><span class="what">{repo.split("/")[-1]}<small>{PAIRS[category]}</small></span>{marks}</button>"""
    panels = "".join(run_panel(arm, *pair[arm]) for arm in MODELS)
    card = f"""<article id="{key}" aria-labelledby="{key}-label">
<h2 id="{key}-label" tabindex="-1">{key}　{repo}</h2>
<p lang="en">{ui.text(spec["issue"])}</p>
<details><summary>父版公开反例</summary><div class="body">{ui.public(parent)}</div></details>
<div class="columns">{panels}</div>
<button type="button" class="back">返回题目列表</button></article>"""
    return pick, card


STYLE = ui.STYLE + """
.columns{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.score{margin-bottom:6px;padding:15px 22px;justify-content:space-between;gap:8px}
.score h2{color:#fff;font-size:16px}
.pairs{display:flex;flex-wrap:wrap;gap:5px 24px;margin:9px 0}
.pairs b{font-size:18px;margin-left:7px;color:var(--blue)}
.totals table{max-width:800px;table-layout:fixed;margin:12px auto}
.totals td,.totals thead th:not(:first-child){text-align:right}
.totals tbody tr:nth-child(2n){background:var(--mist)}
.readout{grid-template-columns:minmax(330px,29%) minmax(0,1fr);gap:26px}
.legend,.select{grid-template-columns:40px minmax(0,1fr) repeat(2,59px)}
.filters{grid-template-columns:1fr 1fr;gap:7px}
input{width:100%;height:40px;border:1px solid var(--slate);border-radius:6px;padding:7px;font:inherit}
.filters label:first-child{grid-column:1/-1}
.what{overflow:hidden;text-overflow:ellipsis}
.arm{border-top:2px solid var(--slate);margin-top:16px}
.arm h3{margin-top:8px}
.arm strong{font-size:14px}
.arm code{display:block}
h4{font-size:14px;margin:16px 0 4px}
.arm table{font-size:13px}
.arm th,.arm td{padding:4px}
@media(max-width:1020px){
.readout{display:block}
.back{display:block;margin-top:16px}
}
@media(max-width:700px){
.columns{grid-template-columns:minmax(0,1fr);gap:0}
.score{padding:12px 14px}
.legend,.select{grid-template-columns:33px minmax(0,1fr) repeat(2,50px)}
.score h2{width:100%}
.totals th,.totals td{padding:4px;font-size:13px}
}
"""

SCRIPT = """
"use strict";
const get = id => document.getElementById(id);
const rows = Array.from(document.querySelectorAll(".select"));
const fields = ["search", "repo", "pair", "source"].map(get);
function select(button, jump) {
  for (const row of rows) {
    row.setAttribute("aria-pressed", String(row === button));
    get(row.getAttribute("aria-controls")).hidden = row !== button;
  }
  if (jump && matchMedia("(max-width:1020px)").matches) {
    const card = get(button.getAttribute("aria-controls"));
    card.querySelector("h2").focus({preventScroll:true});
    card.scrollIntoView({block:"start"});
  }
}
function filter() {
  const [query, repo, pair, source] = fields.map(field => field.value);
  for (const row of rows) {
    const data = row.dataset;
    const issue = get(row.getAttribute("aria-controls")).querySelector("[lang=en]").textContent;
    const searchable = [row.getAttribute("aria-controls"), data.repo, data.symbols, issue].join(" ").toLowerCase();
    row.hidden = Boolean(repo && data.repo !== repo || pair && data.pair !== pair ||
      source && !data.source.split(" ").includes(source) || !searchable.includes(query.trim().toLowerCase()));
  }
  const shown = rows.filter(row => !row.hidden);
  get("empty").hidden = shown.length > 0;
  get("count").textContent = "显示 " + shown.length + " / " + rows.length + " 题";
  select(shown.find(row => row.getAttribute("aria-pressed") === "true") || shown[0], false);
}
for (const field of fields) field.oninput = filter;
for (const row of rows) row.onclick = () => select(row, true);
for (const back of document.querySelectorAll(".back")) back.onclick = () => {
  document.querySelector('.select[aria-pressed="true"]').focus({preventScroll:true});
  get("picker").scrollIntoView({block:"start"});
};
get("reset").onclick = () => {for (const field of fields) field.value = ""; filter(); fields[0].focus();};
filter();
"""


def options(mapping):
    return "".join(f'<option value="{ui.text(k)}">{ui.text(v)}</option>' for k, v in mapping.items())


def render(plan, frozen, report):
    pairs = paired(plan, frozen, report)
    summary = report["summary"]
    scores = "".join(score(arm, summary[arm]) for arm in MODELS)
    counts = "".join(f'<span>{label}<b>{summary["paired"][k]}</b></span>' for k, label in PAIRS.items())
    repos = sorted({task["repository"] for task in plan["tasks"]})
    selectors, cards = [], []
    for spec in plan["tasks"]:
        key = spec["key"]
        pick, card = task(spec, plan["controls"][key]["public"]["parent"], pairs[key])
        selectors.append(pick)
        cards.append(card)
    return f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'none'; style-src {ui.pin(STYLE)}; script-src {ui.pin(SCRIPT)}">
<title>AetherOS · R4-11 双模型配对评测</title><style>{STYLE}</style></head>
<body><header><div>
<svg width="32" height="32" viewBox="0 0 36 36" aria-hidden="true">
<path fill="#8ee2ce" d="M2 30 16 4h5L7 30zm9 0 11-20 12 20h-6l-6-11-6 11z"/>
<circle cx="22" cy="28" r="2.7" fill="#fff"/></svg>
<b>AetherOS</b><small>R4-11 · 离线只读</small></div></header>
<main>
<h1>十道开源缺陷 · 双模型配对评测</h1>
<div class="columns">{scores}</div>
<div class="pairs">{counts}</div>
<p>两组在相同的 10 道题上分别计分，不能合并。每题按最终通过的补丁来源计一次，总通过数包含规则辅助。</p>
{metrics(summary, pairs)}
<div class="readout"><section id="picker" aria-label="查找题目">
<div class="heading"><h2>逐题对比</h2><small id="count" role="status"></small></div>
<div class="filters">
<label>查找题号、描述或函数<input type="search" id="search" autocomplete="off"></label>
<label>仓库<select id="repo"><option value="">全部仓库</option>{options({r: r for r in repos})}</select></label>
<label>配对结果<select id="pair"><option value="">全部结果</option>{options(PAIRS)}</select></label>
<label>任一组通过来源<select id="source"><option value="">全部来源</option>{options(ui.SOURCES)}</select></label>
<button type="button" id="reset">重置筛选</button></div>
<div class="legend"><span>题号</span><span class="what">仓库与结果</span><span>Qwen3</span><span>R1</span></div>
{''.join(selectors)}
<p id="empty" hidden>没有符合条件的任务。请调整筛选条件。</p>
<p>✓ 通过　× 未通过。筛选仅改变逐题列表。</p>
</section><div>{''.join(cards)}</div></div>
<footer>公开反例用于生成和纠错。独立验收只检查封存后的候选，回归和独立检查通过后才进入干净复验。
模型判断仅用于解释编辑意图，实际效果以测试结果为准。</footer>
</main><script>{SCRIPT}</script></body></html>
"""


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--output", type=Path, required=True, help="new HTML file")
    args = cli.parse_args(argv)
    from aetheros.history import eleven_recount
    try:
        page = render(*eleven_recount.checked())
        with args.output.open("xb") as stream:
            stream.write(page.encode("utf-8"))
    except (OSError, KeyError, ValueError, IndexError, TypeError):
        cli.error("cannot verify the evidence or create a new report file")


if __name__ == "__main__":
    main()
