"""Render the audited eight-pair report as one offline HTML file."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.pairs.protocol import context, load, slots
from scripts.aetheros_pairs import EVIDENCE, read_batch, replay


def render():
    policy, batch = read_batch()
    _, report = replay(policy, batch)
    data = {"report": report, "cases": {}}
    observations = load(EVIDENCE / "observations.json")
    for (case, arm), (task, _, result, source), row in zip(slots(), batch, observations, strict=True):
        if arm == "B":
            data["cases"][task.slug] = context(case, arm)[0]
        slot = report["slots"][result["slot"] - 1]
        slot["candidate"] = source
        slot["checks"] = []
        if "independent" in row["values"]:
            for args, expected, actual in zip(json.loads(task.independent.inputs), task.independent.outcomes,
                                              row["values"]["independent"], strict=True):
                observed = json.dumps(actual, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                slot["checks"].append([json.dumps(args, ensure_ascii=False), expected, observed])
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return Path(__file__).with_name("pairs.html").read_text(encoding="utf8").replace(
        "__PAIR_DATA__", raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf8") as f:
        f.write(render())
