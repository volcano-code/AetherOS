"""Replay the public paired experiment, or explicitly run an offline Docker check."""

import argparse
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.pairs.audit import validate_batch, verify_scores
from aetheros.pairs.cases import ROOT
from aetheros.pairs.grade import SUITES, grade, qa, require
from aetheros.pairs.metrics import summarize
from aetheros.pairs.observations import observe, verify_observations
from aetheros.pairs.protocol import FOLDER, digest, load, registered

EVIDENCE = ROOT / "docs/evidence/r3-08"
REGISTRATION = "514612ea6248a84a285fff86fa2e312b8c72818a"
PLAN_SHA = "2e0f47745b051c5f08b05fae54a38b415885d603d0bde73d331ed47b1e4292e1"
FROZEN_SHA = "7bc873cbada0da264eec960c7f84639c5344f53372416ed0c6aeb965b7d59042"
GRADES_SHA = "7b05771d2b040b154e9736e41461b978ab67b7ee507edb9ccd2db0ac2b2f3aec"
OBS_SHA = "ed181dfe74671758adc8840255d9784d62caddf03214c47318ab76088e9b74cd"


def read_batch():
    policy = registered()
    require(digest(policy) == PLAN_SHA, "unexpected plan")
    events = load(EVIDENCE / "frozen.json")
    require(digest(events) == FROZEN_SHA, "unrecognized batch")
    return policy, validate_batch(policy, events, REGISTRATION)


def score(batch):
    scores = []
    for task, _, result, source in batch:
        row = {"slot": result["slot"], "grades": {}}
        if source is not None:
            row["candidate_sha256"] = result["candidate_sha256"]
            for suite in SUITES:
                row["grades"][suite] = grade((task, source, suite))
        scores.append(row)
    verify_scores(batch, scores)
    return scores


def replay(policy, batch):
    scores = load(EVIDENCE / "grades.json")
    require(digest(scores) == GRADES_SHA, "unexpected grading record")
    verify_scores(batch, scores)
    evidence = load(EVIDENCE / "observations.json")
    require(digest(evidence) == OBS_SHA, "unexpected observations")
    verify_observations(batch, scores, evidence)
    summary = summarize(policy, batch, scores)
    require(digest(summary) == digest(load(EVIDENCE / "report.json")), "report drift")
    return scores, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("replay", "qa", "regrade"))
    args = parser.parse_args()
    if args.command == "qa":
        require(digest(registered()) == PLAN_SHA)
        fresh = qa()
        expected = load(FOLDER / "qa.json")
        for a, b in zip(fresh, expected, strict=True):
            for key in ("duration_ms", "run_id"):
                del a[key], b[key]
        require(digest(fresh) == digest(expected), "oracle drift")
        print(json.dumps({"status": "verified", "qa_checks": len(expected)}))
        return
    policy, batch = read_batch()
    scores, summary = replay(policy, batch)
    if args.command == "regrade":
        fresh = observe(batch, scores)
        expected = load(EVIDENCE / "observations.json")
        require(digest([r["values"] for r in fresh]) == digest([r["values"] for r in expected]),
                "observations changed")
        print(json.dumps({"status": "verified", "grades": fresh}))
    else:
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
