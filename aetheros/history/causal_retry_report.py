"""Project verified recovery results without exposing model replies or example payloads."""

from . import (
    causal_native,
    causal_report as base,
    causal_retry_score as score,
    causal_retry_study as study,
)
from .admission import require
from .fourteen_score import same

PUBLISHED = {
    "primary": "392dca77efc31077f7350d90ace796d8ab69b77b072ef70b4aa1b1a878cf8868",
    "extension": "dd598a74f71597daebdad32afc799c9e6248faf66d40a21af4c3f8943f8f5a03",
}
SEARCH = "5159963a84454b6896c21b41b37994a8f704b468dbd99d11c883639aa7ba38fb"
EXPRESSION = {"adaptive": "表达式编辑与纠错", "guided": "上一版模型选取或重写", "rules": "纯规则"}
TRANSFER_SEAL = "bad9ebdfc10767391fe22556691be9fc6d8a8ae5aa5f61b3881a4dc94bf500d7"
TRANSFER = {
    "adaptive_plus": "模型与追加诊断",
    "adaptive": "模型原三轮",
    "rules_plus": "纯规则与追加诊断",
    "rules": "纯规则原三轮",
    "guided": "模型选取或重写",
}
HOLDOUT = "fe3c8da561a42b4310b448370f7676a03806736d079a6e8e98d45c1d918199d5"
NAMES = {"guided": "模型选取或重写", "ordered": "初稿后按序尝试", "rules": "纯规则"}
ORIGINS = {"written": "模型编写", "selected": "模型选取", "rule": "规则选取"}
ACTIONS = {
    "arithmetic": "算术运算",
    "boundary": "比较边界",
    "count": "计数范围",
    "default": "默认值",
    "empty": "空输入",
    "eof": "读取结束",
    "exception": "异常分类",
    "forward": "参数转发",
    "item": "当前迭代项",
    "lookup": "键访问",
    "missing": "缺省输入",
    "prefix": "前缀长度",
    "shape": "结果类型",
    "spacing": "间距",
    "terminate": "终止迭代",
    "unformatted": "保留原文",
    "validation": "输入校验",
    "zero": "分母检查",
    "restrict_branch": "缩小分支条件",
    "postcondition": "退出前补做检查",
    "value_comparison": "按值比较",
    "snapshot": "保存迭代结果",
    "translate_error": "转换异常类型",
    "premature_return": "取消过早返回",
    "numeric_default": "区分空值与数字零",
    "equality_index": "按相等关系查找位置",
}
EFFECTS = {"none": "未改善", "partial": "部分改善", "regression": "新增失败", "all": "全部通过"}
totals = base.totals
STOPS = {
    "no_location": "未确认位置",
    "wrong_location": "定位有误",
    "no_anchor": "无可编辑语句",
    "no_option": "无适用规则",
    "inconclusive": "执行不完整",
    "blocked": "编辑全部被拒",
    "none": "执行后失败数未减少",
    "partial": "曾减少失败数，仍未全过",
    "hidden_failed": "仅公开通过",
    "first": "首次编辑即通过保留",
    "after_static": "只经历静态拒绝后通过保留",
    "recovered": "经历执行失败后通过保留",
}


def stopping_point(arm):
    """Exclusive per-task outcomes. A static rejection doesn't count as a counterexample."""
    status = arm["status"]
    if status == "passed":
        if arm["retry"]:
            return "recovered"
        return "first" if arm["edits"] == 1 else "after_static"
    if status in STOPS:
        return status
    require(status in ("rejected", "failed"), "unknown stop")
    if not arm["executions"]:
        return "blocked"
    if any(e.get("fixed", 0) > e.get("broken", 0) for e in arm["events"]):
        return "partial"
    return "none"


def case(summary, arm, upstream):
    rows = arm["attempts"]
    result = base._case(summary, rows, upstream)
    result.update(origin=summary["origin"], stop=stopping_point(result))
    for row, event in zip(rows, result["events"], strict=True):
        require(row["origin"] in ORIGINS, "invalid attribution")
        event["origin"] = row["origin"]
        if row["origin"] != "written":
            require(row["kind"] in ACTIONS, "unknown intervention")
            event["action"] = row["kind"]
        if move := row.get("movement"):
            event["moved_to"] = base._code(move["to"], r"[AB]:[1-9][0-9]*")
        if row.get("continued"):
            event["continued"] = True
        route = row["route"]
        if route:
            require(
                route["prediction"] in (None, "all", "partial")
                and (route.get("outcome") is None or route["outcome"] in EFFECTS),
                "invalid prediction",
            )
            event.update(
                pick=base._code(route["pick"], r"write|M[1-8]"),
                offered=len(route["offered"]),
                prediction=route["prediction"],
                outcome=route.get("outcome"),
                invalid=bool(route["error"]),
            )
    return result


def project(original, batch, report, native, *, modes=NAMES):
    first = {r["id"]: r for r in original["rows"]}
    same(list(first), list(batch["records"]))
    same(list(first), list(report["tasks"]))
    rows = []
    for key, record in batch["records"].items():
        item = report["tasks"][key]
        prior = first[key]
        same([item["repo"], item["target"]], [prior["repo"], prior["target"]])
        arms = {
            name: case(item["arms"][name], record["arms"][name], native["tasks"][key][name])
            for name in modes
        }
        rows.append(
            dict(
                id=key,
                repo=item["repo"],
                target=item["target"],
                arms=arms,
                positions=dict(
                    kind=prior["positions"]["kind"], changed=prior["positions"]["changed"]
                ),
            )
        )
    summary = {}
    for name in modes:
        values = [row["arms"][name] for row in rows]
        raw = report["totals"][name]
        summary[name] = dict(
            **{k: v for k, v in raw.items() if type(v) is int},
            **{k + "_passes": v for k, v in raw["origins"].items()},
            both_checks=sum(v["upstream"] == "passed" and v["status"] == "passed" for v in values),
            upstream=sum(v["upstream"] == "passed" for v in values),
            retries=sum(v["retry"] for v in values),
            eligible=sum(bool(v["edits"]) for v in values),
        )
        summary[name].update(
            {"stop_" + key: sum(v["stop"] == key for v in values) for key in STOPS}
        )
        same(sum(summary[name]["stop_" + key] for key in STOPS), raw["tasks"])
        same(summary[name]["stop_first"], raw["first_passes"])
        same(summary[name]["stop_recovered"], raw["corrected_hidden"])
        same(sum(raw["origins"].values()), raw["passed"])
        same(raw["corrected_hidden"], sum(v["retry"] and v["status"] == "passed" for v in values))
    guided = [r["arms"]["guided"] for r in rows]
    peer = "ordered" if "ordered" in modes else "adaptive"
    shared = [
        record["arms"]
        for record in batch["records"].values()
        if record["arms"]["guided"]["program"] and record["arms"][peer]["program"]
    ]
    choices = [e for v in guided for e in v["events"] if "pick" in e]
    s = summary["guided"]
    same(s["routes"], len(choices))
    s.update(
        shared=len(shared),
        identical=sum(r["guided"]["modules"] == r[peer]["modules"] for r in shared),
        menu_tasks=sum(any("pick" in e for e in v["events"]) for v in guided),
        predicted_all=sum(e["prediction"] == "all" and e["outcome"] is not None for e in choices),
        predicted_partial=sum(
            e["prediction"] == "partial" and e["outcome"] is not None for e in choices
        ),
        declined=sum(e["pick"] == "write" and not e["invalid"] for e in choices),
        pick_first=sum(e["pick"] == "M1" for e in choices),
    )
    same(s["predicted_all"] + s["predicted_partial"], s["predictions"])
    return dict(rows=rows, summary=summary, paired=report["paired"], physical=report["physical"])


def drafts(previous, batch):
    """Audit the initial draft across two separately sampled runs without publishing text."""
    n = payload = text = action = 0
    same(list(previous["records"]), list(batch["records"]))
    for k, item in batch["records"].items():
        record = previous["records"][k]
        same([item["hit"], item["ticket"]], [record["hit"], record["ticket"]])
        a = record["arms"]["direct"]["attempts"]
        b = item["arms"]["guided"]["attempts"]
        same(bool(a), bool(b))
        if not a:
            continue
        n += 1
        x, y = a[0], b[0]
        first, second = x["turn"], y["turn"]
        payload += int(first["request_sha256"] == second["request_sha256"])
        text += int(first["response"] == second["response"])
        # Count an identical rejection separately from a change in execution outcome.
        fields = ("patch", "executed", "status", "error", "observed")
        action += int(
            study.fingerprint([x.get(f) for f in fields])
            == study.fingerprint([y.get(f) for f in fields])
        )
    return dict(contacted=n, requests=payload, answers=text, outcomes=action)


def _read(scope, original, inputs, batch):
    path = study.EV / scope
    report, native = (study.st.read(path / (name + ".json")) for name in ("report", "native"))
    same(study.fingerprint([batch, report, native]), PUBLISHED[scope])
    answer = study.st.read(study.prior.EV / study.st.POPULATIONS[scope] / "controls.json")
    same(score.summarize(*inputs, batch, answer, report["observations"]), report)
    same(causal_native.native.recount(batch, native["results"], arms=study.MODES), native)
    view = project(original, batch, report, native)
    before = study.st.read(study.st.EV / scope / "frozen.json")
    study.st.prior.check_seal(study.st.inputs(scope)[1], before)
    view["drafts"] = drafts(before, batch)
    return view


def collect(original):
    checked = {}
    for scope in study.st.POPULATIONS:
        inputs = study.inputs(scope)
        batch = study.st.read(study.EV / scope / "frozen.json")
        score.verify(*inputs, batch)
        checked[scope] = inputs, batch
    return {k: _read(k, original[k], *pair) for k, pair in checked.items()}


def fresh(batch, report, native, *, modes=NAMES):
    # Fresh tasks have no historical localization or previous cohort to align against.
    original = dict(
        rows=[
            dict(id=k, repo=t["repo"], target=t["target"], positions=dict(kind="fresh", changed=[]))
            for k, t in report["tasks"].items()
        ]
    )
    view = project(original, batch, report, native, modes=modes)
    fields = ("reproduced", "located", "editable", "probes")
    for row in view["rows"]:
        item = report["tasks"][row["id"]]
        loc = row["locator"] = {k: item[k] for k in fields}
        # In the frozen scores reproduced means a *selected* location.
        # Distinguish a matching probe that did not resolve a name collision.
        point = batch["records"][row["id"]].get("location", {})
        if point.get("ambiguous"):
            require(
                not loc["reproduced"] and point["matches"] and point["choice"] is None,
                "mixed location verdict",
            )
            missing = point["unseen_peers"]
            require(type(missing) is int and missing >= 0, "invalid count")
            loc.update(ambiguous=True, unseen_peers=missing)
    for totals in view["summary"].values():
        totals.update({k: sum(r["locator"][k] for r in view["rows"]) for k in fields})
        totals["ambiguous_tasks"] = sum(bool(r["locator"].get("ambiguous")) for r in view["rows"])
        totals["matching_tasks"] = totals["reproduced"] + totals["ambiguous_tasks"]
    return view


def independent(*, expression=False):
    if expression:
        from . import causal_search_study as trial

        seal, modes = SEARCH, trial.MODES
    else:
        from . import causal_holdout as trial

        seal, modes = HOLDOUT, study.MODES

    data, plan = trial.inputs()
    batch = trial.read(trial.EV / "frozen.json")
    trial.validate(data, plan, batch)
    report, native = (trial.read(trial.EV / (name + ".json")) for name in ("report", "native"))
    same(study.fingerprint([batch, report, native]), seal)
    answer = trial.read(trial.EV / "controls.json")
    same(trial.summarize(data, plan, batch, answer, report["observations"]), report)
    same(causal_native.native.recount(batch, native["results"], arms=modes), native)
    return fresh(batch, report, native, modes=modes)


def interventions(extra):
    """Project diagnostic effects without treating a temporary probe as a candidate."""
    info = extra["diagnosis"]
    facts = []
    for index, probe in enumerate(info["probes"] if info else ()):
        require(probe["force"] is None or type(probe["force"]) is bool, "invalid guard")
        item = dict(at=base._code(probe["at"], r"[AB]:[1-9][0-9]*"), enter=probe["force"])
        if probe["status"] == "measured":
            item["witnesses"] = base.witnesses(
                dict(executed=True, feedback=probe, observed=extra["calls"][index]["observed"])
            )
            if probe.get("new_error_at"):
                item["error_at"] = base._code(probe["new_error_at"], r"[AB]:[1-9][0-9]*")
        facts.append(item)
    return facts


def _pairs(tasks, other):
    pairs = dict(both=[], adaptive_plus_only=[], other_only=[], neither=[])
    for k, t in tasks.items():
        a, b = (t["arms"][n]["passed"] for n in ("adaptive_plus", other))
        key = "both" if a and b else "adaptive_plus_only" if a else "other_only" if b else "neither"
        pairs[key].append(k)
    return pairs


def transfer_view(expanded, report, native):
    from . import causal_transfer as trial

    # Project from the verified ledger. Localization calls and temporary
    # interventions both use the word 'probes' in the raw report.
    records = expanded["records"]
    tasks = {
        k: dict(t, reproduced=trial.base.old.chosen(records[k]["location"]) is not None)
        for k, t in report["tasks"].items()
    }
    paired = {n: _pairs(tasks, n) for n in TRANSFER if n != "adaptive_plus"}
    actual = report["physical"]
    logical = sum(s["requests"] for s in report["totals"].values())
    reused = sum(report["totals"][n]["requests"] for n in trial.EXTEND.values())
    same(logical, actual["requests"] + reused)
    for field in ("requests", "tokens", "completion", "model_ms"):
        same(
            actual[field],
            sum(report["totals"][n][field] for n in trial.base.MODES) + report["additional"][field],
        )
    projection = dict(report, tasks=tasks, paired=paired, physical=dict(actual, reused=reused))
    view = fresh(expanded, projection, native, modes=TRANSFER)
    for name, prefix in trial.EXTEND.items():
        added = executed = accepted = measured = 0
        for row in view["rows"]:
            arm, old = (row["arms"][n] for n in (name, prefix))
            extra = records[row["id"]]["extra"][name]
            arm["interventions"] = interventions(extra)
            arm["added"] = bool(extra["row"])
            same(arm["edits"], old["edits"] + int(arm["added"]))
            same(arm["events"][: old["edits"]], old["events"])
            if old["public"]:
                same(
                    [arm[k] for k in ("public", "status", "origin")],
                    [old[k] for k in ("public", "status", "origin")],
                )
            added += arm["added"]
            executed += arm["executions"] - old["executions"]
            accepted += int(arm["added"] and arm["status"] == "passed")
            measured += len(arm["interventions"])
        s = view["summary"][name]
        same(added, s["extra_edits"])
        same(measured, report["totals"][name]["probes"])
        same(accepted, s["passed"] - view["summary"][prefix]["passed"])
        s.update(branch_probes=measured, extra_executed=executed, extra_passed=accepted)
    return view


def transfer():
    from . import causal_transfer as trial

    data, plan = trial.inputs()
    batch = trial.read(trial.EV / "frozen.json")
    expanded = trial.validate(data, plan, batch)
    report, native = (trial.read(trial.EV / (name + ".json")) for name in ("report", "native"))
    same(study.fingerprint([batch, report, native]), TRANSFER_SEAL)
    answer = trial.read(trial.EV / "controls.json")
    same(trial.summarize(data, plan, batch, answer, report["observations"]), report)
    same(causal_native.native.recount(expanded, native["results"], arms=trial.MODES), native)
    return transfer_view(expanded, report, native)


def _diagnostics(arm):
    results = []
    for measure in arm.get("interventions", []):
        outcome = measure.get("witnesses")
        heading = measure["at"] + (
            " 临时反转条件"
            if measure["enter"] is None
            else " 临时进入分支"
            if measure["enter"]
            else " 临时跳过分支"
        )
        effect = (
            f"修复 {outcome.count('fixed')}，新增失败 {outcome.count('broken')}"
            if outcome
            else "未完整执行"
        )
        if "error_at" in measure:
            effect += "，异常转到 " + measure["error_at"]
        results.append(heading + "，" + effect)
    return "。".join(results)


def _extra(summary):
    lines = [
        "### 追加诊断的单独开销和增量",
        "",
        "| 策略 | 临时分支探测 | 追加执行 / 编辑 | 新增保留通过 | 额外模型请求 | 额外 token |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for n, old in (("adaptive_plus", "adaptive"), ("rules_plus", "rules")):
        a, b = summary[n], summary[old]
        lines.append(
            f"| {TRANSFER[n]} | {a['branch_probes']} | {a['extra_executed']}/{a['extra_edits']} | {a['extra_passed']} | {a['requests'] - b['requests']} | {a['tokens'] - b['tokens']:,} |"
        )
    return lines + [""]


def _table(groups, names=NAMES):
    out = [
        "| 策略 | 保留通过 | 公开通过 | 执行 / 编辑 | 编写执行 / 编写请求 | 保留与上游均过 | 模型编写通过 | 模型选取通过 | 规则选取通过 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    metrics = {name: totals(groups, name) for name in names}
    for name, title in names.items():
        m = metrics[name]
        authored = f"{m['written_runs']}/{m['written']}" if m["written"] else "—"
        out.append(
            f"| {title} | {m['passed']}/{m['tasks']} | {m['public']} | {m['executions']}/{m['edits']} | {authored} | {m['both_checks']} | {m['written_passes']} | {m['selected_passes']} | {m['rule_passes']} |"
        )
    out.extend(
        [
            "",
            "| 策略 | 首次通过保留 | 执行失败后继续 | 纠错后公开通过 | 纠错后保留通过 | 逻辑请求 | token | 模型秒数 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for name, title in names.items():
        m = metrics[name]
        out.append(
            f"| {title} | {m['first_passes']} | {m['retries']} | {m['corrected_public']} | {m['corrected_hidden']} | {m['requests']} | {m['tokens']:,} | {m['model_ms'] / 1000:,.1f} |"
        )
    physical = {
        k: sum(g["physical"][k] for g in groups.values())
        for k in ("requests", "reused", "tokens", "model_ms")
    }
    a = metrics["guided"]
    out += [
        "",
        f"本地模型实际调用 {physical['requests']} 次，复用 {physical['reused']} 次，合计 {physical['tokens']:,} token，模型用时 {physical['model_ms'] / 1000:,.1f} 秒。"
        f"模型在 {a['menu_tasks']} 题中收到候选，选择请求 {a['routes']} 次，选首项 {a['pick_first']} 次，主动要求重写 {a['declined']} 次，选择无效 {a['invalid_routes']} 次。",
        "",
        (
            f"模型原三轮和选取或重写均提交候选的 {a['shared']} 道题中，变更文件内容相同 {a['identical']} 题。"
            if "adaptive_plus" in names
            else f"两种模型策略都提交候选的 {a['shared']} 道题中，变更文件内容相同 {a['identical']} 题。"
        )
        + f"可与实测对照的预测中，预计全部通过 {a['predicted_all']} 次，预计部分改善 {a['predicted_partial']} 次，命中 {a['matched']} 次。",
        "",
    ]
    out += [
        "每题只计入下表一行。失败数与父版的公开结果对比，采用各次完整执行中失败最少的一次分析进展。仍按首次公开全过的提交判定保留成绩。",
        "",
        "| 过程与结果 | " + " | ".join(names.values()) + " |",
        "|---|" + "---:|" * len(names),
    ]
    for key, label in STOPS.items():
        counts = [metrics[n]["stop_" + key] for n in names]
        if any(counts):
            out.append("| " + label + " | " + " | ".join(map(str, counts)) + " |")
    out.append("")
    return out


def _steps(arm):
    parts = []
    for event in arm["events"]:
        fields = [ORIGINS[event["origin"]]]
        if event["stage"] == "recover":
            fields.insert(0, "追加编辑")
        if "pick" in event:
            if event["invalid"]:
                fields.append("选择无效后重写")
            elif event["pick"] == "write":
                fields.append("放弃候选")
            else:
                fields.append(event["pick"] + " / " + str(event["offered"]) + " 项")
            if event["prediction"]:
                fields.append("预判" + EFFECTS[event["prediction"]])
            if event["outcome"]:
                fields.append("实测" + EFFECTS[event["outcome"]])
        if event.get("at"):
            fields.append(event["at"])
        if event.get("action"):
            fields.append(ACTIONS[event["action"]])
        if event.get("moved_to"):
            fields.append("异常转到" + event["moved_to"])
        if event.get("continued"):
            fields.append("保留上一处修改")
        if error := event["error"]:
            fields.append(base.REASONS.get(error, error))
        elif not event.get("outcome"):
            fields.append("公开通过")
        parts.append(" · ".join(fields))
    return " → ".join(parts)


def _bridge(data):
    """Descriptive cross-run comparison on known tasks only."""
    out = [
        "## 与两轮既有结果逐题比较",
        "",
        "这是封存后的回归复盘。三轮沿用同一任务和原定位，诊断、编辑提示和选择预算存在差异。下表列出第二轮模型选取或重写组相对各对照的变化。使用组名和题号共同标识任务。",
        "",
        "| 对照 | 对照通过 | 共同通过 | 新增通过 | 失去通过 | 共同未过 | 净变化 |",
        "|---|---:|---:|---|---|---:|---:|",
    ]
    pairs = []
    for scope, g in data["retry"].items():
        for old, new in zip(data["groups"][scope]["rows"], g["rows"], strict=True):
            same(
                [old[k] for k in ("id", "repo", "target")],
                [new[k] for k in ("id", "repo", "target")],
            )
            pairs.append(
                (
                    data["scopes"][scope] + new["id"],
                    old["arms"],
                    new["arms"]["guided"]["status"] == "passed",
                )
            )
    after = {k for k, _, ok in pairs if ok}
    all_ids = {k for k, _, _ in pairs}
    same(len(all_ids), len(pairs))
    for name, title in (
        ("reliable", "R5-02.1"),
        ("direct", "首轮直接编辑"),
        ("causal", "首轮先诊断再编辑"),
    ):
        before = {k for k, a, _ in pairs if a[name]["status"] == "passed"}
        gains = "、".join(sorted(after - before)) or "无"
        losses = "、".join(sorted(before - after)) or "无"
        out.append(
            f"| {title} | {len(before)} | {len(before & after)} | {gains} | {losses} | {len(all_ids - before - after)} | {len(after) - len(before):+d} |"
        )
    out.append("")
    if all("drafts" in g for g in data["retry"].values()):

        def total(k):
            return sum(g["drafts"][k] for g in data["retry"].values())

        out.extend(
            [
                f"首轮直接编辑和第二轮模型选取或重写各自实际发起初稿请求 {total('contacted')} 次。"
                f"请求摘要相同 {total('requests')} 次，原始回复文本相同 {total('answers')} 次，"
                f"首轮编辑结果相同 {total('outcomes')} 次。编辑结果按补丁摘要、是否执行、状态、错误类型与公开轨迹核对，也包括相同的拒绝。",
                "",
                "跨轮结果只作描述。要评估模型在初稿失败时挑选候选的作用，应优先看本轮与初稿后按序尝试组的配对得失。两者使用同一份初稿，模型选取或重写组可以额外调用模型。",
                "",
            ]
        )
    return out


def markdown(data, *, independent=False, expression=False, extended=False):
    independent = independent or expression or extended
    names = TRANSFER if extended else EXPRESSION if expression else NAMES
    primary = "adaptive_plus" if extended else "adaptive" if expression else "guided"
    key = "transfer" if extended else "search" if expression else "holdout"
    groups = {key: data[key]} if independent else data["retry"]
    scopes = (
        {key: "独立组 C" if extended else "独立组 B" if expression else "独立组"}
        if independent
        else data["scopes"]
    )
    if independent:
        s = groups[key]["summary"][primary]
        lines = [
            "# R5-03.5.2 追加诊断逐题复核"
            if extended
            else "# R5-03.4 独立任务逐题复核"
            if expression
            else "# R5-03.2 独立任务逐题复核",
            "",
            "预先登记的三种策略通过同一次检索定位，分别完成至多三轮编辑。模型和纯规则分别复用自己的三轮记录，增加一次诊断机会。按完整路径统计，所有复用请求在实际用量中只计算一次。详见[预登记方案](protocol.md)。"
            if extended
            else "从问题描述和公开样例检索。三种策略共享定位，独立编辑。新版尝试表达式修改，可根据执行反馈切换假设。请结合[预登记方案](protocol.md)阅读。"
            if expression
            else "从问题描述和公开样例重新检索。三种方法共享定位，两种模型策略共享初稿。单列这组小样本，不并入已知题回归。请结合[预登记方案](protocol.md)阅读。",
            "",
            f"共 {s['tasks']} 题，探测 {s['probes']} 次。至少一次匹配父版行为 {s['matching_tasks']} 题，其中 {s['ambiguous_tasks']} 题因位置不唯一停止。确认位置 {s['reproduced']} 题，命中目标 {s['located']} 题，有可编辑语句 {s['editable']} 题。",
        ]
    else:
        lines = [
            "# R5-03.2 反例纠错逐题复核",
            "",
            "两组都是已公开的历史缺陷。下列三组只改变修复方式。两种模型策略共用初稿，另有纯规则对照。请结合[预登记方案](protocol.md)阅读。",
        ]
    lines += [
        "",
        "每条追加路径最多临时改变两次分支方向、再编辑一次。探测不计作编辑，不能提交。保留通过要求正确定位、所有公开和保留输入通过。仅静态拒绝后的成功不计作执行纠错。"
        if extended
        else "每题最多三次编辑，正确定位并通过全部公开和保留输入才算修复。区分模型编写、模型选中和规则提交。执行失败后继续编辑才计入执行纠错。本轮不复用模型答案。"
        if expression
        else "通过要求定位、公开和保留样例全部合格。执行失败后继续编辑才计入纠错。来源按最后提交的代码归类，选择并不等于编写。各策略展示单独运行时的逻辑开销，实际开销按同题共享回执去重。",
        "",
    ]
    if not independent:
        lines += ["## 两组合计", "", *_table(groups), *_bridge(data)]
    for scope, g in groups.items():
        prefix = "" if independent else scope + "/"
        lines.extend(["## " + scopes[scope], "", *_table({scope: g}, names)])
        if extended:
            lines.extend(_extra(g["summary"]))
        for name, pairs in g["paired"].items():
            gains = "、".join(pairs[primary + "_only"]) or "无"
            losses = "、".join(pairs["other_only"]) or "无"
            lines.extend(
                [
                    f"与{names[name]}相比，双方通过 {len(pairs['both'])} 题，双方未通过 {len(pairs['neither'])} 题。仅{names[primary]}通过的题号为 {gains}。仅对照通过的题号为 {losses}。",
                    "",
                ]
            )
        lines.extend(
            [
                f"[封存回执]({prefix}frozen.json) · [判分]({prefix}report.json) · [上游检查]({prefix}native.json)",
                "",
            ]
        )
        for r in g["rows"]:
            lines.extend([f"### {scopes[scope]} {r['id']} · {r['repo']} · `{r['target']}`", ""])
            if independent:
                loc = r["locator"]
                marks = (
                    f"已复现，位置不唯一，另有 {loc['unseen_peers']} 个同名位置未探测"
                    if loc.get("ambiguous")
                    else "复现"
                    if loc["reproduced"]
                    else "未复现",
                    "命中目标" if loc["located"] else "未命中目标",
                    "可编辑" if loc["editable"] else "无可编辑位置",
                )
                lines.extend([f"探测 {loc['probes']} 次，" + "，".join(marks) + "。", ""])
            lines.extend(
                [
                    "| 策略 | 结果 | 提交来源 | 执行 / 编辑 | 上游测试 | token | 模型秒数 |",
                    "|---|---|---|---:|---|---:|---:|",
                ]
            )
            for name, title in names.items():
                a = r["arms"][name]
                up = base.NATIVE.get(a["upstream"], a["upstream"])
                lines.append(
                    f"| {title} | {base.LABELS[a['status']]} | {ORIGINS.get(a['origin'], '—')} | {a['executions']}/{a['edits']} | {up} | {a['tokens']:,} | {a['model_ms'] / 1000:.1f} |"
                )
            if extended:
                lines.append("")
                for name in ("adaptive_plus", "rules_plus"):
                    path = r["arms"][name]
                    measurement = _diagnostics(path)
                    action = "追加编辑" if path["added"] else "未追加编辑"
                    lines.append(
                        f"- {names[name]}{('，' + measurement) if measurement else ''}，{action}。"
                    )
            best = r["arms"][primary]
            steps = _steps(best)
            lines.extend(["", (steps + "。" if steps else "") + best["note"], ""])
    return "\n".join(lines)
