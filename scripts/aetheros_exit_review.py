"""Secondary analysis of rejected first edits only. Cannot update the primary report."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import exit_review, pair_batch, study_v3 as study
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pair_protocol import load_checked
from aetheros.history.pilot_batch import save
from aetheros.history.pilot_review import equivalent
from aetheros.history.snapshot import digest
from scripts.aetheros_repair_diagnostics import checked, EXPECTED, target_body


def prepare(repo, index):
    jobs, report = checked(repo, index)
    entries, proposed = [], []
    for (case, row, patch), grade in zip(jobs, report["grades"], strict=True):
        summary = dict(slot=row["slot"], status="ineligible")
        entries.append(summary)
        if patch or grade or row["proposal"]["refusals"][:1] != ["protected_effect"]:
            continue
        turn, = [e for e in row["events"] if e["stage"] == "edit"]
        summary["first_edit_sha256"] = fingerprint(turn)
        task = case.inputs(repo)
        try:
            rule, module, diff = exit_review.review(task, row["proposal"]["selected"], row["arm"],
                                                    turn["turn"]["response"])
        except ValueError:
            summary["status"] = "outside_rule"
            continue
        summary.update(status="proposed", proposal=dict(rule=rule, candidate_sha256=digest(module),
                                                        patch_sha256=digest(diff)))
        proposed.append((case, summary, diff))
    return dict(development_only=True, affects_score=False, new_model_calls=0, index_sha256=index,
                rule_sha256=digest(Path(exit_review.__file__).read_bytes()),
                reviewer_sha256=digest(Path(__file__).read_bytes()), entries=entries), proposed


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("mode", choices=("seal", "judge", "replay", "verify"))
    cli.add_argument("--repo", type=Path, required=True)
    cli.add_argument("--dir", type=Path, required=True)
    cli.add_argument("--index-sha256", required=True)
    cli.add_argument("--candidates-sha256")
    cli.add_argument("--report-sha256")
    args = cli.parse_args()
    sealed = args.dir / "candidates.json"
    out = args.dir / "result.json"
    manifest, proposed = prepare(args.repo, args.index_sha256)
    if args.mode == "seal":
        args.dir.mkdir(mode=0o700)
        save(sealed, manifest)
        return dict(candidates_sha256=digest(sealed.read_bytes()), candidates=len(proposed))
    key = args.candidates_sha256
    require(load_checked(sealed, key) == manifest, "candidate mismatch")
    running = args.mode == "judge"
    results = {}
    if running:
        save(args.dir / "started.json", dict(candidates_sha256=key))
    else:
        results = load_checked(out, args.report_sha256)
    seen = set()
    plan = study._read(study.PUBLIC / "plan.json")
    study.validate_controls(plan["controls"], seen)
    ids = set()
    for case, entry, patch in proposed:
        slot = entry["slot"]["id"]
        ids.add(slot)
        grant = pair_batch.approval(entry, key)
        expected = entry["proposal"]["candidate_sha256"]
        tree, module = case.apply(args.repo, patch, expected)
        upstream, native = case.judge_files(args.repo)
        name = EXPECTED[case.key]
        record = dict(grant=grant, tree=tree, same_target_ast=target_body(module, name) == target_body(upstream, name))
        if running:
            after = case.assess(module, native)
            clean = []
            if all(t["matched"] == t["total"] for t in after):
                fresh = case.apply(args.repo, patch, expected)
                require(fresh == (tree, module), "non-reproducible")
                clean = case.assess(fresh[1], native)
            results[slot] = dict(record, after=after, clean=clean)
        row = results[slot]
        require(row == dict(record, after=row["after"], clean=row["clean"]), "review mismatch")
        status = study._grade(entry, {k: row[k] for k in ("grant", "tree", "after", "clean")},
                              key, plan["controls"][case.key]["fixed"], seen)
        if args.mode == "verify":
            require(list(map(equivalent, case.assess(module, native))) == list(map(equivalent, row["after"])),
                    "different observations")
        print(slot, status, file=sys.stderr)
    require(ids == set(results), "unknown slot")
    if running:
        save(out, results)
    return dict(report_sha256=digest(out.read_bytes()), affects_score=False, candidates=len(ids))


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
