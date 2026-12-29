#!/usr/bin/env python3
"""Read only sealed, rescored records. Generate a standalone, script-free R5-02 review."""

import argparse
from html import escape
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import (
    reliable_confirmation as extension,
    reliable_dev,
    reliable_diagnostics,
    reliable_native,
    reliable_score as score,
    reliable_study as study,
)  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from scripts import aetheros_atomic_report as archived  # noqa: E402

EV = study.EV
VERSIONS = {"baseline": "R5-01", "reliable": "R5-02.1", "scoped": "R5-02.2"}
EXTRA_TITLES = """查询不存在的分桶后多出了一个键
元数据错误信息误改了字面花括号
没有保存堆栈时异常渲染失败
控制台流缺失时仍创建包装器
通用平台标签忽略警告选项
合并多个值时吞掉迭代过程中的异常
固定参数缺省时被转换成空元组
到达文件末尾后仍在寻找换行
空的组合空间抛出错误的异常
严格排序不支持仅定义小于比较的对象
依赖组解析失败后仍然写入缓存
空环境变量覆盖命令行参数默认值
连续的堆栈帧缺少源码时解析错位
动态字段出错时提示了整个列表
输入不足时多次触发回调
单个元素的排列返回了列表""".splitlines()
TITLES = """反向切片读完了整个迭代器
递归枚举元类的子类
提示期间重复回显标准输入
通用 ABI 遮住了自由线程标志
指定空平台后仍生成本机标签
Python 3 迭代器的长度提示
空值列表留下多余的键
滑动最大值的并列顺序
分桶列表的步进切片删除
多段邮件正文触发断言
允许重复的组合索引和空池
回调收到了多余的上下文
累加选项显示了多余占位符
负计数引发异常
嵌套条件丢失必要的括号
皮尔逊分布分类遇到零分母
带权计数的严格抽样不足
补全函数名称含非法字符
单个短横线被当成长选项
压缩标签中有空成员
依赖项的直接引用缺少空格
补集运算无法交给另一操作数
移除仅限关键字的参数
零个输入时多出一个空元组""".splitlines()

LABELS = {
    **archived.LABELS,
    "peer_failed": "关联函数未过",
    "no_location": "未定位",
    "wrong_location": "定位偏差",
    "passed": "独立通过",
    "hidden_failed": "保留未过",
    "rejected": "末轮被拒",
    "ineffective_output": "输出与原版相同",
    "runtime_error": "新异常",
    "repeated_output": "重复错误输出",
    "regression": "破坏原有行为",
    "duplicate_rejection": "重复被拦的修改",
    "duplicate_hypothesis": "重复无效假设",
    "mixed_output": "混入无关文字",
    "invalid_reply": "回复格式错误",
    "invalid_header": "控制流头部错误",
    "preserve_suite": "会丢失代码块",
    "missing_return": "缺少返回语句",
    "ineffective": "等价或无效修改",
    "unknown_name": "未知名称",
    "invalid_anchor": "位置无效",
    "constant_guard": "条件恒定",
    "statement_mismatch": "语句类型不匹配",
    "invalid_text": "片段不完整",
    "module_drift": "超出指定范围",
    "invalid_edit": "编辑不合规",
    "overlap": "修改范围重叠",
    "guard_inline": "提取一致条件内的返回表达式",
    "guard_return": "取出返回值",
    "guard_header": "提取条件表达式",
    "header_colon": "补齐控制头冒号",
    "statement_wrapper": "还原语句外层",
    "closing_delimiter": "补齐唯一缺失的闭合符号",
    "literal_escape": "规范字面量转义",
    "label_mismatch": "标签与位置不符",
    "unconfirmed": "执行未确认",
    "roundtrip": "差异回放不一致",
    "incomplete_execution": "未取得完整观测",
    "unbound_local": "局部变量尚未赋值",
    "fix": "语句",
    "operand": "操作数",
    "revision": "表达式",
    "guard": "提前返回",
}
MARK = {
    "rejected": ("r", "×", "未执行"),
    "failed": ("f", "●", "结果不符"),
    "public_pass": ("p", "✓", "公开通过"),
    "inconclusive": ("u", "?", "未确认"),
    "unused": ("", "–", "未发请求"),
}
FILTERS = {
    "all": "全部",
    "wins": "新版独立通过",
    "stuck": "新版未通过",
    "gained": "仅新版通过",
    "lost": "仅旧版通过",
    "revised": "新版多轮纠错",
    "miss": "定位偏差或缺失",
}


UPSTREAM = {
    "passed": "通过",
    "failed": "未通过",
    "dependency_missing": "依赖缺失",
    "missing_data": "测试数据缺失",
    "no_changed_tests": "没有可选的变更测试",
    "no_tests": "未收集到测试",
    "no_submission": "未提交",
    "reference_failed": "上游修复未通过",
    "unsupported_snapshot": "不支持该仓库快照",
    "collection_error": "收集失败",
    "setup_error": "准备失败",
    "unreproduced": "原版未复现",
    "inconclusive": "无法确认",
    "timed_out": "超时",
    "output_limit": "输出超限",
    "runner_failed": "运行失败",
    "invalid_receipt": "无效回执",
}


def label(code):
    return escape(LABELS.get(code, code))


def read_cohort(scope):
    path = EV / scope
    dev = scope == "dev"
    data = study.base.inputs()[0] if dev else study.read(path / "public.json")
    plan = study.read(path / "plan.json")
    extra = scope == "extension"
    arms = extension.ARMS if extra else tuple(study.ARMS)
    same("blind" if extra else scope, plan["scope"])
    batch = study.read(path / ("partial.json" if dev else "frozen.json"))
    answer = study.read((study.base.BASE if dev else path) / "controls.json")
    report = study.read(path / ("matched.json" if dev else "report.json"))
    if dev:
        same(reliable_dev.summarize(batch, report["observations"]), report)
    else:
        grader = extension if extra else score
        same(grader.summarize(data, plan, batch, answer, report["observations"]), report)
        upstream = study.read(path / "native.json")
        same(reliable_native.recount(batch, upstream["results"], arms=arms), upstream)
    older = study.read(study.base.EV / "frozen.json")["records"] if dev else {}
    grades = study.read(study.base.EV / "report.json")["tasks"] if dev else {}
    titles = archived.TITLES if dev else EXTRA_TITLES if extra else TITLES
    diagnostics = {} if dev else reliable_diagnostics.notes(scope)
    cards = []
    for title, (key, ticket) in zip(titles, data["tickets"].items(), strict=True):
        if dev and key == report["unavailable"]:
            continue
        result = report["tasks"][key]
        attempts = {name: arm["attempts"] for name, arm in batch["records"][key]["arms"].items()}
        status = {name: arm["status"] for name, arm in result["arms"].items()}
        obs = dict(report["observations"].get(key, {}))
        if dev:
            obs["baseline"] = grades[key]["observations"]
            attempts["baseline"] = older[key]["attempts"]
            status["baseline"] = grades[key]["status"]
        cards.append(
            dict(
                key=key,
                title=title,
                ticket=ticket,
                task=answer["tasks"][key],
                control=answer["controls"][key],
                rows=attempts,
                arms=arms,
                planner=batch["records"][key]["arms"]["scoped"]["scope_hints"] if extra else [],
                status=status,
                observations=obs,
                upstream=None if dev else upstream["tasks"][key],
                diagnosis=diagnostics.get(key),
                located=result["located"],
            )
        )
    return report, cards


def marker(status):
    cls, symbol, caption = MARK[status]
    return f'<i class="{cls}" role="img" aria-label="{caption}" title="{caption}">{symbol}</i>'


def pair(name, rows, status):
    sequence = "".join(marker(r["status"]) for r in rows) + marker("unused") * (3 - len(rows))
    cls = "ok" if status == "passed" else ""
    return (
        f'<div class="pair"><small>{VERSIONS[name]}</small>'
        f'<div class="trajectory">{sequence}</div><strong class="{cls}">{label(status)}</strong></div>'
    )


def fragment(row):
    """Show the selected model field before normalization. Never render JSON as markup."""
    if not row["executed"]:
        return ""
    text = row["turn"]["response"].strip()
    if "selected" in row and text.startswith("`" * 3) and "\n" in text:
        text = text.split("\n", 1)[1].rsplit("`" * 3, 1)[0]
    try:
        payload = json.loads(text)
        selected = row.get("selected")
        if selected:
            obj = payload[selected]
            body = {"fix": "python", "operand": "instead", "revision": "expression"}.get(selected)
            if body:
                code = obj[body]
            else:
                code = f"when = {obj['when']}\nvalue = {obj['value']}"
            return f"{obj['at']}  {code}"
        return "\n".join(f"{item['at']}  {item['op']}  {item['new']}" for item in payload["edits"])
    except (TypeError, KeyError, ValueError):
        return text


def observation(value):
    tag, data = value
    return f"异常 {data}" if tag == "error" else json.dumps(data, ensure_ascii=False)


def counterexample(inputs, observed, expected):
    for x, a, b in zip(inputs, observed, expected, strict=True):
        if study.fingerprint(a) != study.fingerprint(b):
            data = f"输入 {json.dumps(x, ensure_ascii=False)}\n实际 {observation(a)}\n预期 {observation(b)}"
            return f'<pre class="example">{escape(data)}</pre>'
    return ""


def detail(name, card):
    rows = card["rows"][name]
    status = card["status"][name]
    out = [f"<section><h3>{VERSIONS[name]} · {label(status)}</h3>"]
    if not rows:
        out.append("<p>未确认可复现的入口，没有发出模型请求。</p>")
    for n, row in enumerate(rows, 1):
        turn = row["turn"]
        why = label(row.get("error") or row["status"])
        out.append(
            f'<div class="round">{marker(row["status"])}<b>第 {n} 轮 · {why}</b>'
            f"<small>{turn['usage']['total_tokens']:,} token · {turn['elapsed_ms'] / 1000:.1f} 秒</small></div>"
        )
        if name == "scoped":
            kind = "本轮调整了可用变量和候选位置" if card["planner"][n - 1] else "本轮沿用原提示"
            out.append(f'<small class="hint">{kind}</small>')
        candidates = row.get("candidates", [])
        if candidates:
            cues = []
            for c in candidates:
                state = (
                    label(c["error"])
                    if c["error"]
                    else "已选"
                    if c["role"] == row["selected"]
                    else "备选"
                )
                cues.append(f"{label(c['role'])} {state}")
            out.append(f"<small>{'　'.join(cues)}</small>")
        if row["executed"]:
            # Keep the model's trailing spaces visible inside pre without writing trailing whitespace.
            code = escape(fragment(row)).replace("\n", "&#10;")
            out.append(f"<pre>{code}</pre>")
            for item in candidates:
                if item["role"] == row["selected"] and item.get("repairs"):
                    out.append(
                        "<small>执行前已" + "、".join(map(label, item["repairs"])) + "。 </small>"
                    )
            ticket = card["ticket"]
            results = [obs["value"] for obs in row["observed"]]
            failed = score.failures(row["observed"], ticket["expected"])
            original = set(
                score.failures([{"value": v} for v in ticket["actual"]], ticket["expected"])
            )
            fixed = len(original.difference(failed))
            broken = len(set(failed) - original)
            note = (
                f"修正 {fixed} 项，新增失败 {broken} 项"
                if score.failures(row["observed"], ticket["actual"])
                else "公开结果与原版完全相同"
            )
            out.append(
                f"<small>公开通过 {len(results) - len(failed)}/{len(results)} · {note}</small>"
            )
            if failed:
                out.append(counterexample(ticket["inputs"], results, ticket["expected"]))
    if status in ("hidden_failed", "passed"):
        c = card["control"]
        hidden = c["hidden"]
        expected = [c["after"][i] for i in hidden]
        actual = card["observations"][name]
        hits = sum(
            study.fingerprint(a) == study.fingerprint(b)
            for a, b in zip(actual, expected, strict=True)
        )
        out.append(f'<p class="held">保留通过 {hits}/{len(hidden)}</p>')
        out.append(counterexample([c["rows"][i] for i in hidden], actual, expected))
    if card.get("upstream") and card["upstream"][name] != "no_submission":
        out.append(f"<p>上游变更测试 · {UPSTREAM[card['upstream'][name]]}</p>")
    return "".join(out) + "</section>"


def classes(card):
    old, new = card["arms"]
    passed = card["status"][new] == "passed"
    labels = ["wins" if passed else "stuck"]
    if passed != (card["status"][old] == "passed"):
        labels.append("gained" if passed else "lost")
    if len(card["rows"][new]) > 1:
        labels.append("revised")
    if not card["located"]:
        labels.append("miss")
    return labels


def issue(card):
    task = card["task"]
    repo = escape(task["repo"])
    info = escape(card["ticket"]["issue"])
    parts = []
    panels = []
    for name in card["arms"]:
        parts.append(pair(name, card["rows"][name], card["status"][name]))
        panels.append(detail(name, card))
    diagnosis = f'<p class="note">{escape(card["diagnosis"])}</p>' if card.get("diagnosis") else ""
    source = f"https://github.com/{repo}/commit/{escape(task['fixed'])}"
    return (
        f'<details class="{" ".join(classes(card))}"><summary><div class="issue">'
        f"<small>{escape(card['key'])} · {repo.split('/')[-1]}</small>{escape(card['title'])}</div>"
        f'{"".join(parts)}</summary><div class="detail"><p class="description" lang="en">{info}</p>'
        f'<a href="{source}" target="_blank" rel="noreferrer">上游修复 ↗</a>　'
        f"<code>{escape(task['path'])} · {escape(task['qualified'])}</code>"
        f'{diagnosis}<div class="columns">{"".join(panels)}</div></div></details>'
    )


METRICS = {"coverage": "至少执行一次", "public": "公开通过", "independent": "独立通过"}


def row(name, stats, current):
    css = "row current" if current else "row"
    ratio = stats["executions"] / stats["requests"] if stats["requests"] else None
    value = "无请求" if ratio is None else f"{ratio:.2%}"
    numbers = "".join(
        f'<div class="number" data-caption="{caption}">{stats[key]}<span> / {stats["tasks"]}</span></div>'
        for key, caption in METRICS.items()
    )
    return (
        f'<div class="{css}"><div class="ver">{VERSIONS[name]}</div>'
        f'<div class="meter"><div class="reading"><b>{value}</b>'
        f"{stats['executions']} / {stats['requests']} 次</div>"
        f'<div class="bar"><em style="width:{(ratio or 0):.2%}"></em></div></div>'
        f"{numbers}</div>"
    )


def scoreboard(report, cards):
    totals = report["totals"]
    tags = "".join(f'<div class="metric">{v}</div>' for v in METRICS.values())
    old, new = cards[0]["arms"]
    versions = {k: VERSIONS[k] for k in (old, new)}
    rows = "".join(row(k, totals[k], k == new) for k in versions)
    this = totals[new]
    gained = sum(c["status"][new] == "passed" and c["status"][old] != "passed" for c in cards)
    lost = sum(c["status"][new] != "passed" and c["status"][old] == "passed" for c in cards)
    extra = ""
    if cards[0].get("upstream"):
        parts = [
            f"{v} 通过 {sum(c['upstream'][k] == 'passed' for c in cards)} 题"
            for k, v in versions.items()
        ]
        extra = (
            '<p class="cost">另行复核了提交中变更的上游测试。'
            + "，".join(parts)
            + "。未确认的结果均未计入。</p>"
        )
    cost = "　·　".join(
        f"{version} 消耗 {totals[k]['tokens']:,} token，累计 {totals[k]['model_ms'] / 1000:,.1f} 秒"
        for k, version in versions.items()
    )
    return (
        f'<div class="scoreboard"><div class="matrix"><div class="metric ver">版本</div>'
        f'<div class="measure">模型编辑执行率<span class="goal">目标 60%</span></div>'
        f'{tags}{rows}</div><div class="counts">'
        f"<span>仅新版独立通过 <b>{gained}</b> 题</span><span>仅旧版独立通过 <b>{lost}</b> 题</span>"
        f"<span>新版首次受阻后成功执行 <b>{this['executed_after_rejection']}</b> 题</span>"
        f"<span>执行失败后改到公开通过 <b>{this['corrected_after_execution']}</b> 题</span></div>"
        f'<p class="cost">{cost}。耗时仅统计模型调用。</p>{extra}</div>'
    )


def headings(cards, tag="th"):
    attr = ' scope="col"' if tag == "th" else ""
    return "".join(f"<{tag}{attr}>{VERSIONS[k]}</{tag}>" for k in cards[0]["arms"])


def by_round(cards):
    """Honor the early stop. Each public/independent success belongs to exactly one round."""
    out = []
    for n in range(3):
        cols = []
        for name in cards[0]["arms"]:
            pairs = [
                (c["rows"][name][n], c["status"][name]) for c in cards if len(c["rows"][name]) > n
            ]
            if not pairs:
                cols.append("<td>无请求</td>")
                continue
            executions = sum(row["executed"] for row, _ in pairs)
            public = sum(row["status"] == "public_pass" for row, _ in pairs)
            passed = sum(
                row["status"] == "public_pass" and result == "passed" for row, result in pairs
            )
            cols.append(
                f"<td>{executions}/{len(pairs)} 次<br>公开 {public} · <b>独立 {passed}</b></td>"
            )
        out.append(f'<tr><th scope="row">第 {n + 1} 轮</th>{"".join(cols)}</tr>')
    return (
        '<div class="section"><h2>每轮纠错的结果</h2></div>'
        '<p class="note">上行为本轮执行次数与请求数，下行为本轮新增的通过题数。'
        "公开样例全部通过或执行未确认时即停止，后续各轮的题目不同。</p>"
        f'<table><thead><tr><th scope="col">请求轮次</th>{headings(cards)}</tr></thead>'
        f"<tbody>{''.join(out)}</tbody></table>"
    )


def alternatives(cards):
    rows = [r for c in cards for r in c["rows"][c["arms"][-1]]]
    candidates = [p for r in rows for p in r.get("candidates", [])]
    if not candidates:
        return ""
    blocked = [r for r in rows if r["candidates"] and r["candidates"][0]["error"]]
    rescued = sum(r["executed"] for r in blocked)
    repeats = sum(
        p["error"] in {"duplicate_rejection", "duplicate_hypothesis", "duplicate_ast"}
        for p in candidates
    )
    rejected = sum(p["error"] is not None for p in candidates)
    same_output = sum(r["error"] == "ineffective_output" for r in rows)
    repeated = sum(r["error"] == "repeated_output" for r in rows)
    return (
        f'<p class="note">新版共解析 {len(candidates)} 份候选，检查拦下 {rejected} 份，其中 {repeats} 份为重复编辑或重复假设。'
        f"首选未通过检查的 {len(blocked)} 次请求中，{rescued} 次在同一轮用备选完成了执行。"
        f"实际执行后，有 {same_output} 次结果与原版完全相同，{repeated} 次重复了此前的错误结果。</p>"
    )


def by_effect(report, cards):
    effects = {
        "same_output": "输出与原版完全相同",
        "improved": "修正了原有失败",
        "new_regression": "破坏了原有正确行为",
        "net_improvement": "失败总数减少",
    }
    rows = []
    for field, caption in effects.items():
        cols = []
        for name in cards[0]["arms"]:
            total = report["totals"][name]
            count = total["public_effects"][field]
            text = f"{count}/{total['executions']} 次" if total["executions"] else "无执行"
            cols.append(f"<td>{text}</td>")
        rows.append(f'<tr><th scope="row">{caption}</th>{"".join(cols)}</tr>')
    return (
        '<div class="section"><h2>实际执行后发生了什么</h2></div>'
        '<p class="note">每次完整执行都与父版本的公开输出比较。同一次修改可能修正一个输入，又破坏另一个输入，因此各行会重叠。</p>'
        f'<table><thead><tr><th scope="col">公开样例</th>{headings(cards)}</tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def shared_requests(cards):
    """Only compare the same slot when both versions actually reached that round."""
    old, new = cards[0]["arms"]
    pairs = [
        (x["turn"], y["turn"])
        for card in cards
        for x, y in zip(card["rows"][old], card["rows"][new])
    ]
    same_input = [(x, y) for x, y in pairs if x["request_sha256"] == y["request_sha256"]]
    same_output = sum(x["response"] == y["response"] for x, y in same_input)
    return len(pairs), len(same_input), same_output


def by_repository(cards):
    out = []
    for repo in sorted({c["ticket"]["repo"] for c in cards}):
        cases = [c for c in cards if c["ticket"]["repo"] == repo]
        cols = []
        for name in cards[0]["arms"]:
            rows = [r for c in cases for r in c["rows"][name]]
            executions = sum(r["executed"] for r in rows)
            fixed = sum(c["status"][name] == "passed" for c in cases)
            text = f"{executions}/{len(rows)} 次" if rows else "无请求"
            cols.append(f"<td>{text}<br><b>{fixed}/{len(cases)} 题</b></td>")
        out.append(f'<tr><th scope="row">{escape(repo)}</th>{"".join(cols)}</tr>')
    return (
        '<div class="section"><h2>分仓库表现</h2></div>'
        '<p class="note">每格上行为执行次数与总请求数，下行为独立通过题数与总题数。各仓库单独统计，筛选条件仅影响上方的逐题列表。</p>'
        f'<table><thead><tr><th scope="col">仓库</th>{headings(cards)}</tr></thead>'
        f"<tbody>{''.join(out)}</tbody></table>"
    )


def cohort(scope):
    report, cards = read_cohort(scope)
    n = len(cards)
    repos = len({c["task"]["repo"] for c in cards})
    hidden = sum(len(c["control"]["hidden"]) for c in cards)
    if scope == "extension":
        pairs, identical, repeats = shared_requests(cards)
        intro = (
            f"补充盲测另取 {repos} 个仓库的 {n} 道新题，命中 {report['correct_locations']} 道。"
            f"每题 4 个公开输入，另有 {hidden} 个保留输入。R5-02.2 有 {report['adapted_requests']} 次按需调整提示。"
            f"同题同轮都发出请求的 {pairs} 个位置中，{identical} 个请求内容相同，其中 {repeats} 个回复文本也相同。"
            "两版均独立推理。这批实验在首批结果公布后设计，单独计分。"
        )
    elif scope == "blind":
        intro = (
            f"新缺陷盲测覆盖 {repos} 个开源仓库的 {n} 道历史缺陷。两版共用定位结果，"
            f"其中 {report['correct_locations']} 道命中目标函数。每题有 4 个公开输入，合计另留 {hidden} 个独立输入。"
        )
    else:
        lo, hi = report["full_rate_bounds"]
        intro = (
            f"开发集用于调试。原定 {report['planned']} 题，{escape(report['unavailable'])} 中断且未重试。"
            f"仅对照双方均已封存的 {n} 题，旧版使用归档记录。计入缺失题的不确定性后，"
            f"新版全组执行率在 {lo:.2%} 至 {hi:.2%} 之间。"
        )
    warnings = "".join(
        f'<p class="caveat">{escape(c["key"])} · {escape(c["diagnosis"])}</p>'
        for c in cards
        if c.get("diagnosis") and c["status"][c["arms"][-1]] == "passed"
    )
    options = []
    for value, caption in FILTERS.items():
        count = n if value == "all" else sum(value in classes(c) for c in cards)
        check = " checked" if value == "all" else ""
        options.append(
            f'<label><input type="radio" name="{scope}-filter" value="{value}"{check}>{caption} {count}</label>'
        )
    legend = "".join(f"<span>{marker(k)}{v[2]}</span>" for k, v in MARK.items())
    tasks = "\n".join(issue(c) for c in cards)
    return (
        f'<section class="cohort" id="{scope}-page"><p class="deck">{intro}</p>'
        f'{scoreboard(report, cards)}{warnings}<div class="section"><h2>逐题对照</h2><div class="key">{legend}</div></div>'
        '<p class="note">从左到右为三轮请求。展开查看模型选中的原始片段和首个失败输入。</p>'
        f'<div class="filters" role="group" aria-label="筛选题目">{"".join(options)}</div>'
        f'<div class="tasks"><div class="titles"><span>缺陷</span>{headings(cards, "span")}</div>'
        f"{tasks}</div>{by_round(cards)}{alternatives(cards)}{by_effect(report, cards)}{by_repository(cards)}</section>"
    )


def render():
    template = Path(__file__).with_name("reliable_report.html").read_text(encoding="utf-8")
    same(template.count("<!-- REPORT -->"), 1)
    return template.replace(
        "<!-- REPORT -->", "\n".join(cohort(s) for s in ("blind", "extension", "dev"))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="verify the existing page without writing"
    )
    args = parser.parse_args()
    path = EV / "report.html"
    page = render()
    if args.check:
        same(path.read_bytes().decode("utf-8"), page)
    else:
        path.write_bytes(page.encode("utf-8"))
    print("report", study.digest(page.encode("utf-8")))


if __name__ == "__main__":
    main()
