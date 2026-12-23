"""Translate verified local events for both the bundled replay and the opt-in live run."""
import json

TITLES = {
    "Q1": "颜色掩码超出归一化范围",
    "Q2": "LaTeX 标题漏转义两个字符",
    "Q3": "音频解码忽略分块尺寸",
    "Q4": "缺失年份的 BibTeX 条目",
}
LABELS = dict(pick="选择候选函数", read="只读取证", inspect="诊断", edit="首次编辑",
              probe="公开样例执行", rethink="复核错误假设", correct="替代编辑")
REASONS = dict(
    no_effect="样例输出未改变", regression="破坏了原本正确的样例",
    wrong_behavior="输出仍与预期不符", partial="只修复了部分样例",
    public_pass="公开样例通过", duplicate_ast="替代方案生成了相同的语法树",
    duplicate_edit="重复提交了相同的编辑", stopped="模型主动停止",
    changed_call="函数调用未通过检查。需保留原有调用目标、参数数量和关键字名称。",
    line_range="编辑行号无效。需使用片段中的绝对行号，插入时起止行号须相同。",
    invalid_code="替换代码不符合格式或长度限制。需用空格缩进，最多 40 行、4,096 字节。",
    body_only="编辑超出了函数体的可执行范围。函数签名和说明字符串须保持不变。",
    scope_change="修改超出了获准范围。需保留作用域边界和受保护的控制流。",
    compile_error="应用编辑后的 Python 代码未通过编译检查。",
    invalid_rank="选择的候选序号或读取动作无效。", invalid_decision="诊断后的操作未通过校验。",
    no_matches="未检索到候选函数。", read_limit="已达到读取上限。", off_scope="定位到了授权范围外的文件。",
    unknown="缺少可核实的结果。", unconfirmed_read="无法核实只读操作的结果。",
    unconfirmed_probe="无法核实公开样例的执行结果。", apply_failed="补丁未能应用。",
    invalid_reply="模型回复未通过格式检查。", output_truncated="模型回复被截断。",
    empty_reflection="未完整说明错误假设、证据和替代方案。",
    unbound_counterexample="指定的反例未对应到本次未通过的公开样例。",
    unconfirmed_review="本次假设复核结果无法确认。", unconfirmed_revision="无法确认替代编辑结果。",
    invalid_keyword="关键词参数、行号或错误假设不符合要求。",
    invalid_line="目标行无法独立解析。", ambiguous_call="无法唯一定位要补充关键词参数的调用。",
    not_one_statement="替代代码须为一条不超过 300 个字符的单行语句。",
    invalid_statement="替代语句无法解析。", statement_changed="替代代码需保留原语句类型。",
)


def examples(receipt):
    return "\n".join(
        f"{'✓' if r['passed'] else '×'} {r['input']}\n  预期 {r['expected']}\n  实际 {r['actual']}"
        for r in receipt["examples"]
    )


def event_step(event):
    stage = event["stage"]
    result = {"label": LABELS[stage]}
    if "error" in event:
        category = event["error"]["category"]
        result["text"] = REASONS.get(category, category)
    elif "failure" in event:
        result["text"] = REASONS.get(event["failure"], event["failure"])
    elif stage == "read":
        result["text"] = f"已核对只读 MCP 记录，共 {len(event['proof'])} 次工具操作。"
    elif stage == "probe":
        p = event["public"]
        result.update(text=f"临时索引获准执行，公开样例通过 {p['matched']} / {p['total']}。",
                      code=examples(p))
    else:
        answer = json.loads(event["turn"]["response"])
        if stage == "rethink":
            evidence = []
            if "evidence" in answer:
                evidence.append(f"依据  {answer['evidence']}")
            witness = answer.get("witness")
            if witness:
                if type(witness) is not str:
                    witness = json.dumps(witness, ensure_ascii=False)
                # The single-line policy quotes the input itself, even if it is numeric.
                kind = "编号" if "evidence" in answer else "输入"
                evidence.append(f"模型引用的反例{kind}  {witness}")
            evidence.append(f"替代方案  {answer['alternative']}")
            result.update(text=answer["failed_assumption"],
                          code="\n".join(evidence))
        elif stage in ("pick", "inspect"):
            result["text"] = " · ".join(filter(None, [answer["action"], answer["rank"], answer.get("reason")]))
        else:
            result.update(text=answer.get("failed_assumption") or "模型生成的编辑指令，仍须通过结构检查和执行验证。",
                          code=json.dumps(answer, ensure_ascii=False, indent=2))
    return result


def conclusion(attempt):
    reason = attempt["reason"]
    return dict(label="本次编辑结论", text=REASONS.get(reason, reason))


def live_steps(row):
    """Insert verified refusals before the model's response to each one."""
    steps = []
    attempts = iter(row["proposal"]["attempts"])
    pending = False
    for event in row["events"]:
        # A delegated fix reads the downstream function instead of asking
        # for a separate rethink. Show the original refusal before that read.
        if event["stage"] == "edit":
            pending = len(row["proposal"]["attempts"]) > 1
        elif pending and event["stage"] in ("rethink", "read", "correct"):
            steps.append(conclusion(next(attempts)))
            pending = False
        steps.append(event_step(event))
    steps.extend(conclusion(attempt) for attempt in attempts)
    return steps


def render(plan, frozen, report, index_sha256):
    """First and final are prefixes of one run. A failed prefix never inherits a later grade."""
    cases = []
    for spec, row, metrics, grade in zip(plan["protocol"]["cases"], frozen["rows"], report["rows"],
                                         report["grades"], strict=True):
        key = spec["key"]
        proposal = row["proposal"]
        parent = plan["controls"][key]["public"]["parent"]
        steps = [dict(label="父版本与候选函数", text="混合检索排序与父版本公开样例。",
                      code="\n".join(f"{i}. {hit['path']}  {hit['symbol']}" for i, hit in
                                     enumerate(proposal["matches"], 1)) + "\n\n" + examples(parent))]
        runs = []
        attempts = iter(proposal["attempts"])
        for event in [*row["events"], None]:
            if event is None or event["stage"] == "rethink":
                steps.append(conclusion(next(attempts)))
                if len(proposal["attempts"]) == 1 or event is not None:
                    runs.append(list(steps))
                if event is None:
                    runs.append(list(steps))
                    break
            steps.append(event_step(event))
        views = []
        for i, (arm, label, phase) in enumerate([("A", "首次编辑", "first"), ("B", "最终提交", "final")]):
            stats = metrics[phase]
            g = grade if grade and (i or len(proposal["attempts"]) == 1) else {}
            if g:
                runs[i].append(dict(label="独立判题授权", text="已封存候选，按本地评测协议校验并授权。",
                                    code=g["grant"]["action_sha256"]))
            views.append(dict(arm=arm, label=label, status=stats["status"],
                              selected=(proposal["selected"] or {}).get("symbol", ""),
                              elapsed_ms=stats["elapsed_ms"], steps=runs[i],
                              tokens=(stats["usage"]["total_tokens"] if
                                      stats["attempts"] == stats["confirmed"] else None),
                              after=g.get("after", []), clean=g.get("clean", [])))
        cases.append(dict(key=key, repo=spec["repository"], title=TITLES[key], issue=spec["issue"], runs=views))
    return dict(version="R4-09", index_sha256=index_sha256, cases=cases)
