"""Generate a single offline comparison page from replayed receipts and case notes."""

import argparse
import json
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parent
costs = runpy.run_path(str(ROOT / "costs.py"))
audit = costs["audit"]


def payload(root):
    studies = costs["all_studies"](root)
    notes = audit.parse((root / "notes.json").read_bytes())
    review = audit.parse((root / "diagnosis.json").read_bytes())
    for study in studies:
        secondary = study["kind"] == "supplement"
        folder = root / "supplement" if secondary else root
        records = audit.parse((folder / "frozen.json").read_bytes())["results"]
        evidence = review[study["kind"]]
        audit.expect(audit.raw_hash((folder / "SHA256SUMS").read_bytes()) == evidence["index_sha256"],
                     "different diagnosis batch")
        for obs, data, diag in zip(study["rows"], records, evidence["slots"], strict=True):
            audit.expect(diag["slot"] == obs["id"] and diag["status"] == obs["status"],
                         "different diagnosis row")
            loc = data.get("proposal", {}).get("location", {})
            read = loc.get("citation") or diag.get("selected")
            obs["chosen"] = bool(read)
            read = read or diag.get("inspected")
            if not read:
                trace = data.get("trace", {}).get("location") or {}
                read = next((step["citation"] for step in trace.get("steps", []) if "citation" in step),
                            None)
            obs["citation"] = (f'{read["path"]} · {read["symbol"]} '
                               f'({read["start"]}–{read["end"]})' if read else None)
            obs["options"] = [item.split("::", 1)[1] for item in diag.get("candidates", [])]
            calls, _, _ = costs["breakdown"](folder, data, secondary)
            answers = {s: audit.answer(t) for s, t in calls}
            obs["query"] = answers.get("search", {}).get("query")
            obs["edit"] = {k: v for k, v in answers.get("editor", {}).items()
                           if k in {"before", "replacement"} and answers["editor"].get("action") == "edit"}
            obs["comment"] = notes["slots"][obs["id"]] if secondary else (
                notes["interrupted"] if obs["status"] == "unknown" else notes["missing"])
    return dict(studies=studies, cases=notes["cases"], decisions=notes["decisions"])


def render(root=ROOT):
    raw = json.dumps(payload(root), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    safe = raw.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    template = (root / "comparison.html.in").read_text(encoding="utf-8")
    if template.count("__EVIDENCE__") != 1:
        raise ValueError("expected one report data slot")
    return template.replace("__EVIDENCE__", safe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    html = render()
    with args.output.open("x", encoding="utf-8") as fp:
        fp.write(html)
