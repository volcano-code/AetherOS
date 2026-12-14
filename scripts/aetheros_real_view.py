#!/usr/bin/env python3
"""Render a verified, standalone HTML report. No external resources or live endpoints."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.ledger import canonical_json  # noqa: E402
from aetheros.workbench.queue import _issue  # noqa: E402
from scripts.aetheros_real_score import read, replay  # noqa: E402


def render(report, candidates):
    replay(report, candidates)
    public = {
        "trials": [{**item, "title": _issue(item["issue"])["title"]} for item in report["trials"]],
        "summary": report["summary"], "commit": report["plan"]["commit"][:7],
    }
    template = Path(__file__).with_name("real_batch.html").read_text(encoding="utf-8")
    return template.replace("/*VERIFIED_REPORT*/", canonical_json(public).replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    html = render(read(args.input / "report.json"), read(args.input / "candidates.json"))
    with args.output.open("x", encoding="utf-8") as out:
        out.write(html)


if __name__ == "__main__":
    main()
