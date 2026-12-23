"""R4-10 U04 development regression. Re-execute two previously rejected edits publicly."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import eleven_patch, eleven_preflight, eleven_study, path_patch, path_recount, path_study
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pilot_batch import save
from aetheros.history.snapshot import digest


def counter_diagnostic(repo, frozen):
    """Compare only the static decision. Never run or grade the formerly rejected code."""
    case = eleven_study.cohort()[7]
    row = frozen["rows"][7]
    require(case.key == row["case"] == "V08" and row["arm"] == "q8", "expected V08 baseline")
    cite = row["decision"]["selected"]
    source = case.inputs(repo).files[cite["path"]]
    _, editable = eleven_patch.ten_patch.context(source, cite)
    hashes = []
    for event in row["events"]:
        if event["stage"] not in {"edit", "correct"}:
            continue
        edits = json.loads(event["turn"]["response"])["edits"]
        try:
            eleven_patch.render(source, cite, edits)
        except ValueError as exc:
            require(str(exc) == "unbound_local", "different counter diagnostic")
        else:
            raise ValueError("frozen checker unexpectedly accepted")
        edit, = edits
        label = str(cite["start"] + int(edit["at"]) - 1)
        require("\n" not in edit["new"], "expected single-line edit")
        change = dict(at=label, end=label, new=edit["new"])
        candidate = eleven_patch.ten_patch._splice(source.decode(), cite, [change], editable)
        eleven_preflight.check(source.decode(), candidate, cite)
        hashes.append(digest(candidate.encode()))
    require(hashes == ["09207642c2fdee277f3781cdd033a213ddd71347ffcf64a9198c02350b7bcf69"] * 2,
            "unexpected diagnostic candidate")
    return dict(case="V08", status="static_only", duplicate=True, candidate_sha256=hashes[0])


def run(repo, prior=None):
    plan, _, frozen, report = path_recount.checked()
    case = path_study.cohort()[3]
    row = frozen["rows"][3]
    require(case.key == row["case"] == "U04", "expected the prior development case")
    source = case.inputs(repo).files[case.target]
    cite = row["decision"]["selected"]
    parent = plan["controls"][case.key]["public"]["parent"]
    outputs, seen = [], set()
    for event in row["events"]:
        if event["stage"] not in ("edit", "correct"):
            continue
        answer = json.loads(event["turn"]["response"])["edits"]
        try:
            path_patch.render(source, cite, answer)
        except ValueError as exc:
            require(str(exc) == "unbound_local", "different historical outcome")
        else:
            raise ValueError("historical validator unexpectedly accepted")
        changes = [path_patch._find(source.decode().split("\n"), cite["start"], cite["end"],
                                    edit["find"], edit["replace"]) for edit in answer]
        edits = []
        for change in changes:
            require(change["at"] == change["end"], "unexpected multi-line anchor")
            edits.append(dict(at=str(int(change["at"])-cite["start"]+1), new=change["new"]))
        module, diff, actual = eleven_patch.render(source, cite, edits)
        require(actual == changes, "different edit")
        request = path_study.s.agent._probe(case.key, len(outputs)+1, report["batch_sha256"], parent, diff, module)
        require(request["grant"]["status"] == "approved", "no public permission")
        tree, applied = case.apply(repo, diff, digest(module))
        require(module == applied, "patch drift")
        public = case.probe(applied)
        path_study.s.agent.validate_public(public, seen, parent)
        outputs.append(dict(input_sha256=event["turn"]["sha256"], before="unbound_local", after="accepted",
                            candidate_sha256=digest(module), grant=request["grant"], tree=tree, public=public))
    require(len(outputs) == 2, "missing development proposals")
    result = dict(case=case.key, development_only=True, prior_sha256=report["batch_sha256"], proposals=outputs)
    if prior is not None:
        for a, b in zip(outputs, prior["proposals"], strict=True):
            require(a["public"]["run_id"] != b["public"]["run_id"]
                    and path_study.s.equivalent(a["public"]) == path_study.s.equivalent(b["public"]),
                    "development reproduction drift")
            a["public"] = b["public"]
        require(fingerprint(result) == fingerprint(prior), "development receipt drift")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.repo)
    save(args.output, result)
    print([x["public"]["matched"] for x in result["proposals"]])
