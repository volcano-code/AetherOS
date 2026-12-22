"""Recount and export the frozen experiment without running models, tests or JavaScript."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def load(root, index=None):
    cmd = [sys.executable, "-IB", str(ROOT / "recount.py")]
    if index:
        cmd.extend(("--index-sha256", index))
    summary = json.loads(subprocess.check_output(cmd))
    plan, frozen, report = [json.loads((root / name).read_bytes())
                            for name in ("plan.json", "frozen.json", "report.json")]
    if root != ROOT or summary != report["summary"]:
        raise ValueError("report does not match recount")
    cases = []
    for case in plan["protocol"]["cases"]:
        key = case["key"]
        arms = {}
        for raw, stat, grade in zip(frozen["rows"], report["rows"], report["grades"], strict=True):
            if stat["case"] == key:
                arms[stat["arm"]] = dict(stat=stat, decision=raw["proposal"], events=raw["events"],
                                         after=(grade or {}).get("after", []), clean=(grade or {}).get("clean", []))
        cases.append(dict(key=key, pr=case["pr"], controls=plan["controls"][key], arms=arms))
    def checked(path, expected):
        data = (root / path).read_bytes()
        if sha256(data).hexdigest() != expected:
            raise ValueError("development evidence changed")
        return json.loads(data)

    swap = checked("swap/receipt.json", "3be4f9b954363da2b9d36678bd40fcf00a8537f46be0024988e6f2886865c203")
    guard = checked("guard/report.json", "2a9345ddf3e68876b4e671c975ed118a3f6e67da719bffb111b3e851bec29695")
    return dict(cases=cases, summary=summary, swap=swap, guard=guard["receipt"])


def table(data, output):
    with output.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["运行", "上游编号", "状态", "选中函数", "确认调用", "尝试调用", "MCP 操作",
                         "纠错", "已知输入 Token", "已知输出 Token", "已知 Token 合计", "用量完整",
                         "提案毫秒", "测试毫秒", "回归通过", "回归总数", "独立通过", "独立总数", "复验"])
        for case in data["cases"]:
            for item in case["arms"].values():
                s = item["stat"]
                u = s["usage"]
                scores = [v for suite in item["after"] for v in (suite["matched"], suite["total"])]
                writer.writerow([s["id"], case["pr"], s["status"],
                                 (item["decision"]["selected"] or {}).get("symbol"),
                                 s["confirmed"], s["attempts"], s["mcp_calls"], s["corrections"],
                                 u["prompt_tokens"], u["completion_tokens"], u["total_tokens"],
                                 s["attempts"] == s["confirmed"], s["elapsed_ms"],
                                 s["test_ms"] if scores else None, *(scores or [None]*4),
                                 ("一致" if s["status"] == "passed" else "不一致") if item["clean"] else None])


def page(data, output):
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    encoded = encoded.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    template = (ROOT / "comparison.html.in").read_text(encoding="utf-8")
    if template.count("__DATA__") != 1:
        raise ValueError("missing data placeholder")
    with output.open("x", encoding="utf-8") as out:
        out.write(template.replace("__DATA__", encoded))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html", type=Path, required=True)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--index-sha256")
    args = parser.parse_args()
    study = load(ROOT, args.index_sha256)
    table(study, args.csv)
    page(study, args.html)
