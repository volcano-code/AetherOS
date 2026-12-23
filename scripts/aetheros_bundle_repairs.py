"""Build a deterministic, read-only workbench view from the sealed R4-09 evidence."""
import argparse
import json
from pathlib import Path
import runpy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import followup, study_v4 as study
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.workbench import repair_view as view

INDEX = "e6cd5c2914dcfba9fc05b2e3c18f666ddfc9d2c52f7965a9f7180950f5d37a06"
GROUPS = ("review", "reserve")
EXTRAS = ["synthetic/report.json", "synthetic/strict.json", "witness/report.json", "fault/report.json"]
EXTRAS.append("contracts/report.json")
NOTES = {
    "Q1": "保留原比较表达式和调用结构，只调整选择函数的两个数值常量。",
    "Q2": "跨空行确定缩进，在已有字符串处理后追加两次字面量替换。",
    "Q3": "拒绝修改入口签名后，追到同模块唯一委托实现。模型补读并提出一个关键字参数。",
    "Q4": "保留相邻条件分支的起始行，只允许给原分支追加同一局部列表的默认字段。",
}


def result(grade, status):
    if not grade:
        return "未获独立判题资格，结论为 " + status + "。"
    text = []
    for k, label in (("after", "初测"), ("clean", "干净复测")):
        if grade[k]:
            a, b = grade[k]
            text.append(f"{label}回归 {a['matched']}/{a['total']}，独立检查 {b['matched']}/{b['total']}")
    return "。".join(text) + "。"


def timeline(spec, row, stats, grade):
    key = row["case"]
    require(key == spec["key"] == stats["case"], "mixed cases")
    title = "修复通过" if stats["status"] == "passed" else "未通过"
    steps = [dict(label=f"{key} · {spec['repository']} · {title}",
                  text=result(grade, stats["status"]) + "\n" + NOTES.get(key, spec["issue"]))]
    events = row["events"]
    if row["reused"]:
        start = row["reused"]
        steps.append(dict(label="复用原首答", text="定位与首答沿用冻结记录，以下只计新增开销。",
                          code=json.loads(events[start-1]["turn"]["response"])["replacement"]))
        steps.extend(view.event_step(e) for e in events[start:])
    else:
        steps.extend(view.live_steps(row))
    tokens = stats["usage"]["total_tokens"] or 0
    steps.append(dict(label="新增用量与判题记录",
                      text=f"本地推理 {stats['attempts']} 次，已计量 {stats['confirmed']} 次，共 {tokens} Token。"
                      f"提案 {stats['elapsed_ms']/1000:.3f} 秒，判题 {stats['grade_ms']/1000:.3f} 秒。",
                      code=(row["proposal"]["attempts"][-1]["patch_sha256"] or "")))
    return steps


def synthetic(items):
    first, strict, witness = (items[key] for key in EXTRAS[:3])
    require(not first["recovered"] and strict["reason"] == "unbound_counterexample"
            and strict["turns"] == witness["turns"][:1] and witness["recovered"]
            and [(r["matched"], r["total"]) for r in witness["checks"]] ==
            [(2, 3), (2, 3), (3, 3), (5, 5), (5, 5)], "unexpected synthetic history")
    return [
        dict(label="人工注入 · 把 0 当作缺省值",
             text="首轮模型重复了错误补丁。第二轮引用反例时附加了解释，被严格匹配规则拦截。",
             code="return value or default\nresolve_count(0, 8) → 8    期待 0"),
        view.event_step(witness["turns"][0]),
        dict(label="沿用诊断，重新生成一条语句",
             text="允许准确输入后附说明。带条件提示的替代编辑通过公开样例 3/3，独立检查两次均为 5/5。",
             code=json.loads(witness["edit"])["replacement"])]


def fault(report):
    trajectory = report["trajectory"]
    seed = trajectory["config"]["injected"]
    steps = [dict(label="回归检查 · 人工设置的首答",
                  text="以下为替代补丁的判题结果。" + result(report["grade"], report["status"]),
                  code=seed["replacement"])]
    steps.extend(view.event_step(e) for e in trajectory["events"])
    return steps


def build(folder=study.PUBLIC):
    require(digest((folder / "SHA256SUMS").read_bytes()) == INDEX, "unexpected original index")
    original = runpy.run_path(str(study.PUBLIC / "recount.py"))["verify"](folder)
    data = view.render(*original, INDEX)
    paths = [f"{group}/{name}.json" for group in GROUPS for name in ("plan", "frozen", "report")] + EXTRAS
    lines = (folder / "SUPPLEMENT.sha256").read_text(encoding="ascii").splitlines()
    items = {}
    for name, line in zip(paths, lines, strict=True):
        raw = (folder / name).read_bytes()
        require(line == digest(raw) + "  " + name, "supplement changed")
        items[name] = json.loads(raw)
    for group in GROUPS:
        plan, frozen, report = [items[f"{group}/{k}.json"] for k in ("plan", "frozen", "report")]
        batch = digest((folder / group / "frozen.json").read_bytes())
        require(plan["protocol"]["mode"] == group
                and frozen["plan_sha256"] == digest((folder / group / "plan.json").read_bytes())
                and followup.score(plan, frozen, batch, report["grades"]) == report, "invalid follow-up")
        data[group] = {}
        for i, (spec, row, stats, grade) in enumerate(zip(
                plan["protocol"]["cases"], frozen["rows"], report["rows"], report["grades"], strict=True)):
            followup.check_reuse(row, original[1]["rows"][i] if group == "review" else None)
            data[group][row["case"]] = timeline(spec, row, stats, grade)
    data["synthetic"] = synthetic(items)
    data["fault"] = fault(items["fault/report.json"])
    lab = items["contracts/report.json"]
    require(lab["sealed"]["config"]["development_only"] is True
            and lab["sealed"]["config"]["archive"] == items["reserve/report.json"]["batch_sha256"],
            "unbound development study")
    for key, row, status, grade in zip(followup.KEYS["reserve"], lab["sealed"]["rows"],
                                       lab["statuses"], lab["grades"], strict=True):
        require(row["slot"]["case"] == key, "incorrect development task")
        verified = study._grade(row, grade, study.fingerprint(lab["sealed"]),
                                items["reserve/plan.json"]["controls"][key]["fixed"], set())
        require(verified == status, "unconfirmed result")
        event = row["event"]
        answer = event.get("turn", {})
        steps = data["reserve"][key]
        used = answer.get("metrics", {}).get("usage", {}).get("total_tokens", "未知")
        steps.append(dict(label="另列 · 事后开发复验",
                          text="在已知失败后增加受限动作，沿用原定位。新增一次本地推理，"
                          f"Token 用量为 {used}。此项不计入新题成绩。"))
        step = view.event_step(event)
        step["label"] = "模型选择结构化编辑"
        steps.append(step)
        if row["probe"]:
            steps.append(view.event_step(dict(stage="probe", public=row["probe"]["public"])))
        steps.append(dict(label="开发复验结论", text=result(grade, status)))
    return data


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True, help="new JSON file")
    path = cli.parse_args().output
    study.save(path, build())
    print(digest(path.read_bytes()))


if __name__ == "__main__":
    main()
