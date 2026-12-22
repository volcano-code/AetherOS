"""Make the six-slot HTML and CSV from the pinned local evidence using only the standard library."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parent
INDEX = "06641e44e8152049e43bcf4bbae1db519b28ad2f5b0ebbe58a090246307bc0a3"
ANCILLARY = {
    "diagnostics.json": "114d10fbf2be2bfac124b12c3c374bffd0ef90d2b560445bfb16a017c3a7bcc1",
    "review/candidates.json": "92204659e80de3eba6a8cb57e2eb1d1edb58e4bb53c1e55022ad5c31be6ab97e",
    "review/result.json": "ca3d163bab055381827226140568f3bef7eaac187cebd76878e0b63e9e442356",
}


def load():
    audit = runpy.run_path(str(ROOT / "recount.py"))
    summary = audit["check"](ROOT, INDEX)
    plan, batch, report, _ = audit["load"](ROOT, INDEX)

    def checked(path):
        raw = (ROOT / path).read_bytes()
        if sha256(raw).hexdigest() != ANCILLARY[path]:
            raise ValueError("diagnostic record changed")
        return json.loads(raw)

    diag, review, results = map(checked, ANCILLARY)
    if diag["index_sha256"] != INDEX or review["index_sha256"] != INDEX or review["affects_score"]:
        raise ValueError("different evaluation")
    cases = {c["key"]: dict(pr=c["pr"], issue=c["issue"], controls=plan["controls"][c["key"]],
                            ranking=diag["cases"][c["key"]], arms={}) for c in plan["protocol"]["cases"]}
    for row, stat, grade in zip(batch["rows"], report["rows"], report["grades"], strict=True):
        events = []
        for event in row["events"]:
            stage = event["stage"]
            if "turn" in event:
                turn = event["turn"]
                events.append(dict(stage=stage, data=json.loads(turn["response"]),
                                   tokens=turn["metrics"]["usage"]["total_tokens"]))
            elif "error" in event:
                e = event["error"]
                events.append(dict(stage=stage, error=e["category"],
                                   tokens=(e["usage"] or {}).get("total_tokens")))
            else:
                events.append(dict(stage=stage, tools=len(event["proof"])))
        cases[stat["case"]]["arms"][row["arm"]] = dict(
            stat=stat, decision=row["proposal"], coverage=diag["slots"][stat["id"]], events=events,
            after=(grade or {}).get("after", []), clean=(grade or {}).get("clean", []))
    return dict(cases=cases, summary=summary, retrieval=diag["retrieval"],
                review=review["entries"], extra=results, index=INDEX)


def rows(data):
    yield ["位置", "上游编号", "结果", "目标函数排名", "选中函数", "命中目标", "已计量", "推理次数",
           "MCP操作", "纠错次数", "输入Token", "输出Token", "已知总Token", "用量完整", "提案毫秒",
           "其中BGE毫秒", "测试毫秒", "回归通过", "回归总数", "独立通过", "独立总数", "新副本通过", "拒绝原因"]
    for case in data["cases"].values():
        for arm, route in (("A", "hybrid"), ("B", "fused")):
            detail = case["arms"][arm]
            s, decision = detail["stat"], detail["decision"]
            u = s["usage"]
            tests = [n for suite in detail["after"] for n in [suite["matched"], suite["total"]]]
            yield [s["id"], case["pr"], s["status"], case["ranking"]["rank"][route],
                   (decision["selected"] or {}).get("symbol"), detail["coverage"]["target_selected"],
                   s["confirmed"], s["attempts"], s["mcp_calls"], s["corrections"],
                   u["prompt_tokens"], u["completion_tokens"], u["total_tokens"],
                   s["confirmed"] == s["attempts"], s["elapsed_ms"], s["encoding_ms"],
                   s["test_ms"] if tests else None, *(tests or [None]*4),
                   s["status"] == "passed" if detail["clean"] else None,
                   " / ".join(decision["refusals"])]


def page(data):
    content = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    content = content.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    template = (ROOT / "comparison.html.in").read_text(encoding="utf-8")
    if template.count("__DATA__") != 1:
        raise ValueError("expected a single report slot")
    return template.replace("__DATA__", content)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--html", required=True, type=Path)
    cli.add_argument("--csv", required=True, type=Path)
    args = cli.parse_args()
    if args.html.exists() or args.csv.exists() or args.html.resolve() == args.csv.resolve():
        cli.error("choose two distinct unused output paths")
    data = load()
    text = page(data)
    with args.csv.open("x", encoding="utf-8-sig", newline="") as csv_out:
        csv.writer(csv_out).writerows(rows(data))
    with args.html.open("x", encoding="utf-8") as html_out:
        html_out.write(text)


if __name__ == "__main__":
    main()
