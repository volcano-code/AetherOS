"""Controlled real-module regression. A deliberately bad mask edit replaces the first model edit.

Only the two follow-up turns are new. Drive the actual adaptive generator.
Keep results separate from both the reviewed tasks and the transfer score.
"""
import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import adaptive, followup as study, study_v4 as s
from aetheros.history.admission import require
from aetheros.history.snapshot import digest

SEED = dict(action="edit", start="155", end="155",
            replacement="mask = torch.where(temp == color, 1.0, 1.0).float()")


async def exercise(repo, folder, recorded=None):
    original = s.approved_plan(repo, s.PUBLIC / "plan.json", study.ORIGINAL)
    row = s.pair_protocol.load_checked(s.PUBLIC / "frozen.json", study.ARCHIVE)["rows"][0]
    key, case = row["case"], s.holdout.cohort()[0]
    require(key == case.key == "Q1", "changed fixture")
    control = original["controls"][key]
    parent = control["public"]["parent"]
    config = dict(case=key, script=digest(Path(__file__).read_bytes()),
                  policy=adaptive.binding(study.ORIGINAL), archive=study.ARCHIVE,
                  injected=SEED, affects_score=False)
    if recorded is None:
        folder.mkdir(mode=0o700)
        s.save(folder / "started.json", config)
    else:
        require(recorded["trajectory"]["config"] == config, "policy drift")
    seen = set()
    s.validate_controls(original["controls"], seen)
    flow = adaptive.plan(key, case.inputs(repo), row["index"], parent, s.fingerprint(config))
    step = next(flow)
    for event in adaptive.prefix_events(row)[:-1]:
        s.agent._verify(step, event, seen, parent)
        step = flow.send(event)
    require(step["stage"] == "edit", "missing injection point")
    # This seed is fixture data. Never issue a receipt or count a model turn for it.
    step = flow.send(dict(turn=dict(response=json.dumps(SEED))))
    events = []
    try:
        while True:
            request, patch = s.agent.unpack(step)
            stage = request["stage"]
            require(stage in ("probe", "rethink", "correct") and len(events) < 4, "unexpected event")
            event = dict(stage=stage, input_sha256=s.fingerprint(request))
            if recorded is None:
                s.save(folder / f"{len(events)}-{stage}.started", event)
            else:
                event = recorded["trajectory"]["events"][len(events)]
                s.agent._verify(request, event, seen, parent)
            if stage == "probe":
                require(request["grant"]["status"] == "approved"
                        and digest(patch) == request["proposal"]["patch_sha256"], "unapproved patch")
                tree, module = case.apply(repo, patch, request["proposal"]["candidate_sha256"])
                actual = case.probe(module)
                if recorded is None:
                    event.update(grant=request["grant"], tree=tree, public=actual)
                else:
                    require(tree == event["tree"] and s.equivalent(actual) == s.equivalent(event["public"]),
                            "public test drift")
                if not events:
                    require(s.agent.classify(parent, actual) == "regression", "inconclusive seed")
            elif recorded is None:
                provider = s.agent.edit_turn if stage == "correct" else s.agent.receipt_v2
                try:
                    event["turn"] = await provider.generate(request["goal"], system=request["system"])
                except s.agent.receipt_v2.ReceiptError as exc:
                    event["error"] = s.agent._problem(exc)
            if recorded is None:
                s.save(folder / f"{len(events)}-{stage}.json", event)
                s.agent._verify(request, event, seen, parent)
            events.append(event)
            step = flow.send(event)
    except StopIteration as done:
        proposal, patches = done.value
    trajectory = dict(config=config, events=events, proposal=proposal)
    if recorded is None:
        s.save(folder / "sealed.json", trajectory)
    else:
        require(trajectory == recorded["trajectory"], "trajectory drift")
    seal = s.fingerprint(trajectory)
    final = s._final(dict(case=key, proposal=proposal))
    grade = None
    if final["proposal"]["status"] == "proposed":
        grant = s.pair_batch.approval(final, seal)
        require(grant["status"] == "approved", "grade not approved")
        if recorded is None:
            s.save(folder / "grade.started", grant)
        _, native = case.judge_files(repo)
        grade = dict(grant=grant, tree=events[-1]["tree"], after=[], clean=[])
        for label in ("after", "clean"):
            tree, module = case.apply(repo, patches[-1], final["proposal"]["candidate_sha256"])
            require(tree == grade["tree"], "different patch")
            actual = case.assess(module, native)
            if recorded is not None:
                saved = recorded["grade"][label]
                require(list(map(s.equivalent, actual)) == list(map(s.equivalent, saved)), "test drift")
                actual = saved
            grade[label] = actual
            if any(r["matched"] < r["total"] for r in actual):
                break
    status = s._grade(final, grade, seal, control["fixed"], seen)
    result = dict(trajectory=trajectory, grade=grade, status=status)
    if recorded is None:
        s.save(folder / "report.json", result)
    else:
        require(recorded == result, "report drift")
    return status


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("mode", choices=("run", "verify"))
    cli.add_argument("--repo", type=Path, required=True)
    cli.add_argument("--dir", type=Path, required=True)
    cli.add_argument("--report-sha256")
    args = cli.parse_args()
    path = args.dir / "report.json"
    recorded = s.pair_protocol.load_checked(path, args.report_sha256) if args.mode == "verify" else None
    require(args.mode == "run" or isinstance(recorded, dict), "missing report")
    status = asyncio.run(exercise(args.repo, args.dir, recorded))
    print(json.dumps(dict(status=status, report_sha256=digest(path.read_bytes()))))


if __name__ == "__main__":
    main()
