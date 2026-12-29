"""Curated, read-only comparison of published Python repair paths.

The workbench never opens user jobs, executes code or calls a provider here.
Only the pinned public excerpts, input values, and observed per-line facts
are displayed. Labels about attribution and interpretation are editorial.
"""

from aetheros.workbench import causal_evidence, causal_interventions
from aetheros.workbench.causal_inspector import changes, trace
from . import causal_search_study as study
from .admit_runner import fingerprint
from .fourteen_score import same
from .snapshot import digest

SOURCE = "5f1e5118586f4cd2b30036ea8db55e9519caac981697661bc6cef030621d6ac8"
EVIDENCE = "64e66afc4b777483150262e7886e0353ae72e48b915bb72c630d3d32b62c6324"
GRADES = "766433243402bf83efc88dfd405f3016ae7771834e0b6fcb6e6d6356121d69b1"
CASES = {
    "F04": (
        "boltons · 空样本分位数",
        "输入为数据、分位数、默认值。空样本要返回配置的默认值。",
        "父版与补丁走过相同的行。A:9 的表达式增加了空数据判断，避免在空列表中按位置取值。另在完整 Stats 类上复核了 13 个输入。",
    ),
    "F03": (
        "click · 流包装与提前返回",
        "用平台标志、输出类所属模块和包装层数模拟流。这里没有运行真正的 Windows 环境。",
        "平台判断会跳过后面的解包逻辑。临时跳过提前返回能恢复四项公开行为。规则从原代码删除这段提前返回，再独立执行。选择第 3 个输入可查看两次解包。",
    ),
    "F09": (
        "packaging · 缺省数字",
        "输入为预发布标志和数字。传入标志但省略数字时应当使用零。",
        "强行进入分支会暴露 int(None) 的 TypeError。首版规则只补缺省值，公开检查全过，但整数零仍被当作假值。此处保留这次不完整的修复，后来的改进不回填。",
    ),
    "F02": (
        "packaging · 文件名异常",
        "wheel 文件名中的版本字段无效时，对外应抛出文件名异常。调用环境简化了版本解析器。",
        "补丁捕获 InvalidVersion，再抛出 InvalidWheelFilename。最后仍有异常，类型符合约定。这个修复只覆盖 wheel 入口，不能推断 sdist 也已修好。",
    ),
}


def records():
    batch, followup, data, grades, report, excerpts = (
        study.read(study.EV / (k + ".json"))
        for k in ("frozen", "followup", "public", "controls", "report", "excerpts")
    )
    same(fingerprint([batch, followup, data]), EVIDENCE)
    same(fingerprint([grades, report]), GRADES)
    same(fingerprint(excerpts), SOURCE)
    same(list(excerpts), list(CASES))
    for k, labels in CASES.items():
        original = k == "F04"
        item = batch["records"][k]
        ticket = data["tickets"][k]
        hit = study.old.hit(item)
        controls = grades["controls"][k]
        note = None if original else followup["records"][k]
        name = "adaptive" if original else "additional_rules"
        source = report if original else followup
        observed = source["observations"][k][name]
        want = [controls["after"][i] for i in controls["hidden"]]
        held = sum(fingerprint(x) == fingerprint(y) for x, y in zip(observed, want, strict=True))
        arm = (item if original else note)["arms"][name]
        (row,) = arm["attempts"]
        same(row["origin"], "written" if original else "rule")
        same(row["status"], "public_pass")
        same([v["value"] for v in hit["observations"]], ticket["actual"])
        same([v["value"] for v in row["observed"]], ticket["expected"])
        before, after = (excerpts[k][s] for s in ("parent", "candidate"))
        same(digest("\n".join(after.values()).encode()), arm["program"])
        left, right = changes(before, after)
        paths = {"parent": (before, hit["observations"], left)}
        if note and note["diagnosis"]["probes"]:
            (fact,) = note["diagnosis"]["probes"]
            at = fact["at"]
            flow = causal_evidence.Flow(before)
            experiment = causal_interventions._experiment(before, at, flow.nodes[at], fact["force"])
            same(fingerprint(experiment["A"]), fact["experiment"])
            paths["probe"] = (experiment, note["calls"][0]["observed"], [at])
        paths["candidate"] = (after, row["observed"], right)
        yield (
            k,
            ticket,
            hit,
            paths,
            dict(
                key=k,
                title=labels[0],
                context=labels[1],
                lesson=labels[2],
                original=original,
                revision=ticket["parent"][:10],
                file=hit["sites"]["A"]["path"],
                symbol=hit["sites"]["A"]["symbol"],
                held=held,
                total=len(want),
                args=ticket["inputs"],
                want=ticket["expected"],
            ),
        )


def _display(source):
    return [
        dict(
            header,
            variants={
                name: trace(*values[:2], ticket, values[-1]) for name, values in paths.items()
            },
        )
        for _, ticket, _, paths, header in source
    ]


def examples():
    return _display(records())


# These examples were added after C was disclosed. They share no score
# with the corresponding unsuccessful independent attempts.
REVIEW = {
    "F01": (
        "boltons · 裁剪比例上限",
        "输入为样本和裁剪比例。比例必须小于 0.5。选择第一个输入，对照初稿与候选，二者只在等号边界上表现不同。",
        "模型初稿增加了一道检查，修好两个输入。0.5 仍被接收。复核步骤用反例收紧边界，合并了两道重复的检查。另在原始 Stats 类复核了缓存是否正确失效。",
        "规则修正模型初稿",
    ),
    "F04": (
        "boltons · 切片长度",
        "输入为分块列表、分块大小上限和目标位置。过大的块要按上限的一半向下取整拆分。实际包另用 insert 检查顺序。",
        "父版在 A:10 切片时抛出 TypeError。回看 half_limit 的写入位置 A:7。运行记录显示，整数上限经过除法后变成浮点数。新规则只改计算长度的语句，保留原循环。纯规则也得到相同补丁。",
        "纯规则也能修复",
    ),
    "F08": (
        "packaging · 已解析的版本对象",
        "输入为是否预先解析和版本字符串。已是版本对象时无需再次构造。这里用简化解析器，另用原包检验了全部 12 个输入。",
        "首次校验认为 version 可能未赋值。但是异常分支会直接返回。补充正常退出路径检查后，原来的模型表达式通过校验。上游对应测试由 11/12 到 12/12。",
        "复用被误拦的模型原稿",
    ),
}
REVIEW_INPUT = "e5cd647d7cd3341f02b34ecc4fb45525bab3e2d7dfe227b9b4835cb179be3c25"
REVIEW_GRADE = "41e166f8c440d8ea9fe12abc69161cdb42e9de5976137240679920763f598a03"


def review_records():
    from aetheros.workbench import reliable_agent
    from . import causal_transfer as panel

    root = panel.EV / "review"
    data, plan = panel.inputs()
    batch = panel.read(panel.EV / "frozen.json")
    ledger, checks, src = [
        panel.read(root / (k + ".json")) for k in ("extra", "checks", "excerpts")
    ]
    same(fingerprint([ledger, checks]), REVIEW_GRADE)
    same(fingerprint(src), REVIEW_INPUT)
    same(fingerprint(batch), ledger["parent"])
    same(ledger["cohort"], "disclosed")
    records = panel.validate(data, plan, batch)["records"]
    same(list(src), list(REVIEW))
    mode = "adaptive_plus"
    for k, labels in REVIEW.items():
        original = records[k]["arms"][mode]
        hit = study.old.hit(records[k])
        ticket = data["tickets"][k]
        registration = ledger["records"][k][mode]
        row = registration["row"]
        same(registration["prefix"], fingerprint(original))
        same([original["program"], row["status"], row["turn"]], [None, "public_pass", None])
        same(checks["tasks"][k][mode]["passed"], True)
        held = len(checks["observations"][k][mode])
        before, after = src[k]["parent"], src[k]["candidate"]
        same([o["value"] for o in hit["observations"]], ticket["actual"])
        same([o["value"] for o in row["observed"]], ticket["expected"])
        same(reliable_agent._syntax(after), row["syntax"])
        same(fingerprint(after["A"]), row["program"])
        same(digest(after["A"].encode()), registration["program"])
        left, right = changes(before, after)
        paths = {"parent": (before, hit["observations"], left)}
        if k == "F01":
            partial = src[k]["partial"]
            first = original["attempts"][0]
            same(first["syntax"], reliable_agent._syntax(partial))
            same(first["feedback"]["failed"], [0])
            paths["partial"] = (partial, first["observed"], changes(before, partial)[1])
        paths["candidate"] = (after, row["observed"], right)
        yield (
            k,
            ticket,
            hit,
            paths,
            dict(
                key="C-" + k,
                title=labels[0],
                context=labels[1],
                lesson=labels[2],
                attribution=labels[3],
                panel="C",
                number=k,
                original=False,
                revision=ticket["parent"][:10],
                file=hit["sites"]["A"]["path"],
                symbol=hit["sites"]["A"]["symbol"],
                held=held,
                total=held,
                args=ticket["inputs"],
                want=ticket["expected"],
            ),
        )


def reviews():
    return _display(review_records())
