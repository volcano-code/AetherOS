"""After scoring only. Test the very first rejected N3-B edit without another inference."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import recursive_edit, study_v2 as study
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pilot_batch import save
from aetheros.history.pilot_review import equivalent
from aetheros.history.snapshot import digest

PLAN = "5a4be36a3932ab57711ee9d1d0c66a27313185b51f4fe068542e936a85eede31"
BATCH = "be972c04b24d43a419e60c3cf09c240ad2ab0ef7636f607f9e57d8a945490e71"
REPORT = "60b9570587832cfdfc31d59c77909804101b053ed289ac059cbbdca7260e614f"


def original(repo):
    root = study.PUBLIC
    plan = study.approved_plan(repo, root / "plan.json", PLAN)
    frozen = study.pair_protocol.load_checked(root / "frozen.json", BATCH)
    report = study.pair_protocol.load_checked(root / "report.json", REPORT)
    require(study.score(plan, frozen, BATCH, report["grades"]) == report, "original score changed")
    case, row, rejected = study.reconstruct(repo, frozen, PLAN)[-1]
    require(row["slot"]["id"] == "N3-B" and rejected is None and row["proposal"]["status"] == "invalid"
            and row["proposal"]["refusals"][0] == "protected_effect", "wrong development trace")
    event, = [e for e in row["events"] if e["stage"] == "edit"]
    task = case.inputs(repo)
    cite = row["proposal"]["selected"]
    require(cite["path"] == task.target and cite["revision"] == task.revision, "wrong writable scope")
    module, patch = recursive_edit.render(task.files[task.target], cite, event["turn"]["response"])
    proposal = dict(posthoc=True, affects_score=False, new_model_calls=0, original_report=REPORT,
                    slot=row["slot"]["id"], first_edit_sha256=fingerprint(event),
                    candidate_sha256=digest(module), patch_sha256=digest(patch),
                    rule_sha256=digest(Path(recursive_edit.__file__).read_bytes()))
    return case, proposal, patch, plan["controls"][case.key]["fixed"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=("seal", "judge", "replay", "verify"))
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--receipt-sha256")
    args = parser.parse_args()
    folder, repo = args.dir, args.repo
    case, proposal, patch, fixed = original(repo)
    candidate = folder / "candidate.json"
    observed = folder / "receipt.json"
    if args.mode == "seal":
        folder.mkdir(mode=0o700)
        save(candidate, proposal)
        return dict(candidate_sha256=digest(candidate.read_bytes()))
    require(proposal == study.pair_protocol.load_checked(candidate, args.candidate_sha256), "different swap")
    grant = study.pair_batch.approval(dict(slot=dict(id="posthoc-N3-B"), proposal=proposal), args.candidate_sha256)
    if args.mode == "judge":
        require(not observed.exists(), "already checked")
        save(folder / "started.json", grant)

    def apply():
        result = case.apply(repo, patch, proposal["candidate_sha256"])
        require(result is not None, "unapplied edit")
        return result

    tree, module = apply()
    upstream, native = case.judge_files(repo)
    meta = dict(approval=grant, candidate_tree=tree, matches_upstream_module=module == upstream,
                candidate_sha256=args.candidate_sha256, posthoc=True, affects_score=False)
    if args.mode == "judge":
        first = case.assess(module, native)
        clean = []
        if all(r["matched"] == r["total"] for r in first):
            fresh = apply()
            require(fresh == (tree, module), "changed application")
            clean = case.assess(fresh[1], native)
        save(observed, dict(meta, after=first, clean=clean))
        return dict(receipt_sha256=digest(observed.read_bytes()))
    result = study.pair_protocol.load_checked(observed, args.receipt_sha256)
    require(result == dict(meta, after=result["after"], clean=result["clean"]), "wrong receipt")
    used = set()
    first, clean = result["after"], result["clean"]
    study._runs(first, fixed, used)
    passed = all(r["matched"] == r["total"] for r in first)
    if passed:
        study._runs(clean, fixed, used)
        require(list(map(equivalent, first)) == list(map(equivalent, clean)), "recheck failed")
    else:
        require(not clean, "unexpected retest")
    if args.mode == "verify":
        require(list(map(equivalent, case.assess(module, native))) == list(map(equivalent, first)),
                "observations changed")
    return dict(status="passed" if passed else "failed", posthoc=True,
                matches_upstream_module=meta["matches_upstream_module"])


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
