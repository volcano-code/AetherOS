"""R4-09 archive as development controls. Bypasses localization, excluded from R4-10."""
import argparse
import asyncio
from contextlib import nullcontext
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import ten_agent as agent, ten_study as study, reserve_cases
from aetheros.history.admission import require
from aetheros.history.pilot_batch import save

s = study.s
BASE = "96d007ba33fa027cddc6fa304b3d98277c350705577b75af6e060f73bc6125e3"
PREVIOUS = "090474b2c8368538a162042fbd9acc83fa2174e10f5179582f1dc9155cb1aec7"


async def run(repo, work, record):
    controls = s.pair_protocol.load_checked(s.PUBLIC / "reserve/plan.json", BASE)["controls"]
    rows = s.pair_protocol.load_checked(s.PUBLIC / "reserve/frozen.json", PREVIOUS)["rows"]
    pin = study.fingerprint(dict(development_only=True, original=PREVIOUS,
                                 model=agent.model.profile(), program=study.digest(Path(__file__).read_bytes())))
    answers = []
    if record is None:
        save(work / "started.json", dict(pin=pin))
    else:
        require(pin == record["pin"], "changed program")
    seen = set()
    async with (agent.model.session() if record is None else nullcontext()) as active:
        for i, (case, row) in enumerate(zip(reserve_cases.cohort(), rows, strict=True)):
            cite, key = row["proposal"]["selected"], case.key
            parent = controls[key]["public"]["parent"]
            flow = agent.repair(key, case.inputs(repo), cite, parent, pin,
                                dict(selected=cite, attempts=[]))
            events = []
            try:
                step = next(flow)
                while True:
                    prompt, diff = s.agent.unpack(step)
                    stage = prompt["stage"]
                    event = dict(stage=stage, input_sha256=study.fingerprint(prompt))
                    if diff is not None:
                        require(prompt["grant"]["status"] == "approved"
                                and study.digest(diff) == prompt["proposal"]["patch_sha256"], "unauthorized")
                        tree, module = case.apply(repo, diff, prompt["proposal"]["candidate_sha256"])
                        observed = case.probe(module)
                        if record is not None:
                            saved = record["rows"][i]["events"][len(events)]["public"]
                            require(s.equivalent(saved) == s.equivalent(observed), "different observation")
                            observed = saved
                        event.update(grant=prompt["grant"], tree=tree, public=observed)
                    elif record is not None:
                        event["turn"] = record["rows"][i]["events"][len(events)]["turn"]
                    elif stage == "edit":
                        event["turn"] = s._read(work / (key+"-dev.json"))
                    else:
                        event["turn"] = await active[0](prompt)
                    response = agent.check(prompt, event, parent, seen)
                    events.append(event)
                    step = flow.send(response)
            except StopIteration as end:
                decision, diff = end.value
            output = dict(case=key, events=events, decision=decision)
            if diff:
                slot = study.final(output)
                grant = s.pair_batch.approval(slot, study.fingerprint(output))
                before = record["rows"][i].get("grade") if record else None
                grade = study.assess(case, repo, output, diff, grant, before)
                output["grade"] = before or grade
                output["status"] = s._grade(slot, output["grade"], study.fingerprint(
                    dict(case=key, events=events, decision=decision)), controls[key]["fixed"], seen)
            answers.append(output)
            print(key, output.get("status", decision["status"]),
                  [(a["origin"], a["reason"]) for a in decision["attempts"]], flush=True)
    result = dict(pin=pin, development_only=True, reused_localization=True, rows=answers)
    if record is None:
        save(work / "development.json", result)
    else:
        require(record == result, "development evidence mismatch")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--collect", action="store_true")
    args = parser.parse_args()
    asyncio.run(run(args.repo, args.work, None if args.collect else
                    s._read(args.work / "development.json")))
