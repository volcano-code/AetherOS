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


def render(report, candidates, *, comparison=None):
    groups = [(report, candidates)]
    if comparison:
        other, _ = comparison

        def conditions(data):
            return {k: v for k, v in data["plan"].items() if k != "commit"}

        if (conditions(report) != conditions(other)
                or report["sealed_ledger_head"] == other["sealed_ledger_head"]):
            raise ValueError("expected separate batches with matching evaluation policies")
        groups.append(comparison)
    public = []
    for data, sources in groups:
        replay(data, sources)
        public.append({
            "trials": [{**item, "title": _issue(item["issue"])["title"]} for item in data["trials"]],
            "summary": data["summary"], "commit": data["plan"]["commit"][:7],
        })
    template = Path(__file__).with_name("real_batch.html").read_text(encoding="utf-8")
    return template.replace("/*VERIFIED_REPORT*/", canonical_json(public).replace("<", r"\u003c"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--comparison", type=Path, help="separate repeat of the same full plan")
    args = parser.parse_args()

    def load(folder):
        return read(folder / "report.json"), read(folder / "candidates.json")

    html = render(*load(args.input), comparison=load(args.comparison) if args.comparison else None)
    with args.output.open("x", encoding="utf-8") as out:
        out.write(html)


if __name__ == "__main__":
    main()
