"""Verified, presentation-only projection of the two R5-03 regression cohorts.

There is no model, repository access or evaluation of edited code in this path.
The optional path viewer includes only pinned, reviewed excerpts of published
source and public examples. Never serialize private jobs or full response fields.
"""

from collections import Counter
import re

from aetheros.workbench.causal_outcomes import witnesses
from . import causal_native as native, causal_score as score, causal_study as study
from .admission import require
from .fourteen_score import same

ARMS = ("causal", "direct", "reliable")
SCOPES = {"primary": "主组", "extension": "补充组"}
# Post-seal receipts, independent of formatting of the published page.
PUBLISHED = {
    "primary": "aee0d0fe92df26e31a304a44e86390071dee5587ef0a6fe00e54ee1f0828fc97",
    "extension": "8afbe0e9f84f4300fd1b71cc077d4b85111a91d02ec2e483ec500535e2ddfd19",
}
ALIGNMENT = "67a98e6a83a126200685415ee348a6b11da16ae2d60edb1a35878c8ec03d543c"

LABELS = {
    "passed": "保留通过",
    "hidden_failed": "仅公开通过",
    "no_location": "未定位",
    "wrong_location": "定位有误",
    "no_option": "无适用规则",
    "no_anchor": "无可编辑语句",
    "inconclusive": "执行不完整",
    "rejected": "校验拒绝",
    "failed": "公开未通过",
}
FAULTS = {
    "boundary": "边界条件",
    "computation": "计算",
    "state": "状态",
    "exception": "异常路径",
    "default": "默认值",
    "iteration": "迭代",
    "propagation": "参数传递",
    "format": "格式",
    "guard": "条件判断",
    "unresolved": "回退",
}
TOOLS = {"data": "数据流", "branch": "分支", "contract": "调用约定", "exception": "异常"}
REASONS = {
    "wrong_result": "结果有误",
    "regression": "破坏正常样例",
    "ineffective_output": "输出未改变",
    "repeated_output": "重复输出",
    "runtime_error": "引入异常",
    "invalid_reply": "回复无效",
    "duplicate_hypothesis": "重复假设",
    "duplicate_rejection": "重复被拒修改",
    "duplicate_ast": "重复补丁",
    "contradicted_goal": "期望类型矛盾",
    "output_truncated": "回复截断",
    "incomplete_execution": "执行不完整",
    "no_change": "代码未改变",
    "unknown_name": "名称未定义",
    "syntax_error": "语法错误",
    "compile_error": "无法编译",
    "protected_effect": "影响受保护操作",
    "unchanged": "语法树未改变",
    "ineffective": "有效逻辑未改变",
    "invalid_header": "分支或循环头格式无效",
    "unbound_local": "局部变量可能尚未赋值",
    "preserve_suite": "未保留原语句块",
    "lost_default_provider": "移除了原有默认值来源",
    "loop_boundary": "可能扩大循环的执行范围",
    "new_call": "新增了未允许的调用",
    "shadowed_name": "遮蔽原有名称",
    "signature_mismatch": "实参与函数签名不匹配",
    "call_arity": "函数参数数量不符",
    "duplicate_keyword": "关键字参数重复",
    "lost_callback": "绕过原有回调",
    "invalid_anchor": "位置不在允许范围内",
    "no_executable_anchor": "无可编辑表达式",
    "predicate_drift": "改动了原有语句结构",
    "invalid_expression": "表达式无效",
    "diagnostic_only": "仅可用于临时探测",
    "constant_guard": "分支条件含恒定项",
}
NATIVE = {
    "passed": "通过",
    "failed": "未通过",
    "no_submission": "未提交",
    "inconclusive": "不可比",
    "no_changed_tests": "无变更测试",
    "unsupported_snapshot": "不支持该快照",
    "unreproduced": "父版未复现",
    "reference_failed": "修复版失败",
    "collection_error": "收集失败",
    "dependency_missing": "缺少依赖",
    "no_tests": "无测试",
    "timed_out": "超时",
    "invalid_receipt": "回执未通过核对",
    "missing_data": "缺少测试数据",
    "setup_error": "准备测试时出错",
    "output_limit": "超出输出上限",
    "runner_failed": "测试未正常结束",
}


def _code(value, pattern=r"[a-z][a-z0-9_]{0,63}"):
    require(isinstance(value, str) and re.fullmatch(pattern, value), "invalid report category")
    return value


def _event(row):
    error = _code(row["error"]) if row["error"] else None
    result = dict(stage=_code(row["stage"]), status=_code(row["status"]), error=error)
    if row["stage"] in score.DIAGNOSTICS:
        plan = row["plan"]
        require(plan["tool"] in TOOLS and plan["fault"] in FAULTS, "invalid diagnosis")
        # Only line labels and the diagnostic categories survive projection.
        result.update(
            at=_code(plan["at"], r"[AB]:[1-9][0-9]*"), tool=plan["tool"], fault=plan["fault"]
        )
    elif row["executed"]:
        facts = row["feedback"]
        result.update(
            witnesses=witnesses(row),
            fixed=len(facts["repaired"]),
            broken=len(facts["regressed"]),
            remaining=len(facts["failed"]),
        )
        if row.get("at"):
            result["at"] = _code(row["at"], r"[AB]:[1-9][0-9]*")
        if row.get("relationship"):
            result["relation"] = _code(row["relationship"])
    return result


def _case(summary, rows, upstream):
    events = [_event(row) for row in rows]
    plans = [r for r in events if r["stage"] in score.DIAGNOSTICS]
    edits = [r for r in events if r["stage"] not in score.DIAGNOSTICS]
    parent_masks = {
        tuple(v in ("fixed", "still") for v in edit["witnesses"])
        for edit in edits
        if "witnesses" in edit
    }
    require(len(parent_masks) <= 1, "public examples changed between edits")
    require(summary["status"] in LABELS, "unexpected verdict")
    retry = any(r["status"] == "failed" for r in edits[:-1])
    last = next((r for r in reversed(edits) if r["status"] == "failed"), None)
    if summary["status"] == "no_option":
        note = "原位置没有通过静态检查的适用变换。"
    elif summary["status"] == "no_anchor":
        note = "复现位置缺少可编辑语句，检查控制流和语句边界。"
    elif summary["status"] in ("no_location", "wrong_location"):
        note = "复核入口和原有定位。"
    elif summary["status"] == "inconclusive":
        note = "执行记录不完整，不能判定补丁效果。"
    elif summary["status"] == "passed":
        note = "公开和保留样例均通过。"
        if upstream != "passed":
            note += "上游测试尚未确认该修复。"
    elif summary["status"] == "hidden_failed":
        note = "公开样例不足以约束行为，补充边界和反例。"
    elif last:
        note = {
            "runtime_error": "出现新的异常，检查异常来源和参数类型。",
            "regression": "修改影响了原本正常的路径，检查分支范围。",
            "ineffective_output": "修改未改变可见结果，回溯值的来源和控制条件。",
            "repeated_output": "再次产生相同结果，改查另一条数据或控制依赖。",
        }.get(last["error"], "公开结果仍有偏差，对照预期值和实际路径。")
    else:
        note = "未取得完整执行结果，先复核输出格式与编辑约束。"
    return dict(
        **{
            k: summary[k]
            for k in ("status", "public", "edits", "executions", "requests", "tokens", "model_ms")
        },
        upstream=_code(upstream),
        note=note,
        events=events,
        retry=retry,
        moved=len(plans) > 1 and plans[0]["at"] != plans[-1]["at"],
    )


def _group(scope, report, batch, past, upstream, old_upstream):
    rows = []
    for key, t in report["tasks"].items():
        arms = {}
        for name in ARMS:
            source, tests = (past, old_upstream) if name == "reliable" else (batch, upstream)
            attempts = source["records"][key]["arms"][name]["attempts"]
            arms[name] = _case(t["arms"][name], attempts, tests["tasks"][key][name])
        rows.append(dict(id=key, repo=t["repo"], target=t["target"], arms=arms))
    summary = {}
    for name in ARMS:
        values = [r["arms"][name] for r in rows]
        events = [e for v in values for e in v["events"]]
        metrics = report["totals"][name]
        summary[name] = dict(
            **{
                k: metrics[k]
                for k in (
                    "tasks",
                    "contacted",
                    "requests",
                    "public",
                    "passed",
                    "edits",
                    "executions",
                    "coverage",
                    "reconsidered",
                    "fallbacks",
                    "corrected_public",
                    "corrected_hidden",
                    "tokens",
                    "completion",
                    "model_ms",
                )
            },
            diagnostic_calls=metrics["diagnostics"]["requests"],
            diagnostic_tokens=metrics["diagnostics"]["tokens"],
            diagnostic_ms=metrics["diagnostics"]["model_ms"],
            contradictions=sum(e["error"] == "contradicted_goal" for e in events),
            moved=sum(v["moved"] for v in values),
            retries=sum(v["retry"] for v in values),
            upstream=sum(v["upstream"] == "passed" for v in values),
            both_checks=sum(v["upstream"] == "passed" and v["status"] == "passed" for v in values),
        )
        same(
            summary[name]["corrected_hidden"],
            sum(v["retry"] and v["status"] == "passed" for v in values),
        )
    return dict(rows=rows, summary=summary, paired=report["paired"])


def _read(scope, inputs, batch):
    path = study.EV / scope
    previous = study.prior.EV / study.POPULATIONS[scope]
    report, upstream = (study.read(path / (name + ".json")) for name in ("report", "native"))
    past, _ = score.archive(scope)
    old_upstream = study.read(previous / "native.json")
    same(study.fingerprint([batch, report, upstream, old_upstream]), PUBLISHED[scope])
    answer = study.read(previous / "controls.json")
    same(score.summarize(*inputs, batch, answer, report["observations"]), report)
    same(native.recount(batch, upstream["results"]), upstream)
    names = tuple(past["records"][next(iter(past["records"]))]["arms"])
    same(native.native.recount(past, old_upstream["results"], arms=names), old_upstream)
    return _group(scope, report, batch, past, upstream, old_upstream)


def collect():
    verified = {}
    for scope in study.POPULATIONS:
        inputs = study.inputs(scope)
        batch = study.read(study.EV / scope / "frozen.json")
        score.verify(*inputs, batch)
        verified[scope] = inputs, batch
    return {scope: _read(scope, *item) for scope, item in verified.items()}


def dashboard(*, include_retry=True):
    from . import causal_exhibits, causal_retry_report as retry, causal_walkthrough

    groups = collect()
    analysis = study.read(study.EV / "alignment.json")
    same(study.fingerprint(analysis), ALIGNMENT)
    for key, group in groups.items():
        position = analysis[key]
        for row in group["rows"]:
            ref = position["tasks"][row["id"]]["reference"]
            row["positions"] = {k: ref[k] for k in ("kind", "choices", "changed")}
        counts = position["choice"]
        group["summary"]["causal"].update(
            comparable=counts["all"].get("changed", 0),
            first_match=counts["all"].get("first", 0),
            rank_match=counts["all"].get("ranked", 0),
            multi=counts["multiple"].get("changed", 0),
            multi_match=counts["multiple"].get("first", 0),
        )
    return dict(
        examples=causal_walkthrough.examples(),
        real=causal_exhibits.examples() + causal_exhibits.reviews() if include_retry else None,
        groups=groups,
        retry=retry.collect(groups) if include_retry else None,
        holdout=retry.independent() if include_retry else None,
        search=retry.independent(expression=True) if include_retry else None,
        transfer=retry.transfer() if include_retry else None,
        actions=retry.ACTIONS,
        stops=retry.STOPS,
        labels=LABELS,
        faults=FAULTS,
        reasons=REASONS,
        tools=TOOLS,
        native=NATIVE,
        scopes=SCOPES,
    )


def totals(groups, name):
    combined = Counter()
    for group in groups.values():
        combined.update(group["summary"][name])
    return dict(combined)
