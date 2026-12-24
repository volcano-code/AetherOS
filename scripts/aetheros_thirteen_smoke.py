"""Separate, previously-seen humanize #320 integration exercise; never enters the 20-task score."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import eleven_patch, humanize_contract as human
from aetheros.history.admission import require, save_new
from aetheros.history.snapshot import digest
from aetheros.workbench import anchored, local_execution as engine
from aetheros.workbench.local_repository import Repository

ISSUE = ("fractional prints two minus signs for negative mixed fractions. Only the whole part "
         "of a mixed number carries the sign. Preserve proper fractions, integers and positive numbers.")
ARM = "q8"


def check_proof(cite, text, proofs, seen):
    for i, proof in enumerate(proofs):
        part = text.encode()[:1024].decode("utf-8", errors="ignore")
        ref = dict(cite, part=i, function_digest=cite["sha256"], sha256=digest(part.encode()))
        engine.evidence_read.verify(ref, part, proof, seen)
        text = text[len(part):]
    require(not text, "incomplete evidence")


def exercise(path, output, replay):
    repo = Repository.open(str(path)+"::"+human.PARENT)
    cite = repo.search(ISSUE)[0]
    require(cite["symbol"] == "fractional" and cite["path"] == "src/humanize/number.py", "wrong function")
    source = repo.files[cite["path"]]
    job = dict(issue=ISSUE, citation=cite, model=ARM)
    seen, modules = set(), set()
    runs = []
    if replay:
        recorded = json.loads((output/"smoke.json").read_bytes())
    else:
        output.mkdir()
    for n in range(2):
        if replay:
            original = recorded["attempts"][n]
            proofs, turn = original["proofs"], original["turn"]
        else:
            save_new(output/f"{n}.request", job)
            answer = engine.propose(repo, job)
            save_new(output/f"{n}.response", answer)
            proofs, turn = answer["proofs"], answer["turn"]
        check_proof(cite, repo.excerpt(cite), proofs, seen)
        prompt = anchored.request(ISSUE, source, cite, job.get("feedback"))
        edits, error = anchored.response(prompt, turn, ARM)
        record = dict(proofs=proofs, turn=turn, edits=edits)
        if not error:
            try:
                # Reproduce the original R4-13 decision. Review with the revised
                # workbench only after both model responses have been sealed.
                candidate, _, _ = eleven_patch.render(source, dict(cite, path="src/"+cite["path"]), edits)
            except ValueError as exc:
                error = str(exc)[:80]
            else:
                if digest(candidate) in modules:
                    error = "duplicate"
                else:
                    modules.add(digest(candidate))
                    record.update(module=digest(candidate))
                    result = human.run_suite(path, candidate, "development")
                    record["development"] = result["matched"]
                    if result["matched"] != result["total"]:
                        error = "test_failed"
        record.update(error=error)
        runs.append(record)
        if error is None:
            break
        job["feedback"] = dict(error=error, previous=str(edits)[:340],
                               test=f'{record["development"]}/20 upstream checks passed'
                               if "development" in record else "")
    results = dict(issue=ISSUE, citation=cite, arm=ARM, attempts=runs)
    for suite in ("development", "independent"):
        old = human.run_suite(path, source, suite, original=True)
        results[suite] = dict(before=old["matched"], total=old["total"])
        if not error:
            new = human.run_suite(path, candidate, suite)
            results[suite]["after"] = new["matched"]
    if replay:
        require(recorded == results, "different smoke result")
    else:
        save_new(output/"smoke.json", results)
    print([x["error"] for x in runs], results["development"], results["independent"])
    return repo, results


def review(path, repo, recorded):
    cite = recorded["citation"]
    results = {}
    # A manually authored positive control tests the validator only. It must
    # never be counted as an autonomous repair or sent to the model.
    control = dict(at="62", new='return f"{whole_number:.0f} {abs(numerator):.0f}/{denominator:.0f}"')
    for kind, edits in [("recorded_second", recorded["attempts"][1]["edits"]),
                        ("manual_control", [control])]:
        module, _ = engine.render(repo, cite, edits)
        row = dict(module=digest(module))
        for suite in ("development", "independent"):
            row[suite] = human.run_suite(path, module, suite)["matched"]
        results[kind] = row
    print(results)
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--replay", action="store_true")
    cli.add_argument("--review", action="store_true", help="replay both validator controls")
    flags = cli.parse_args()
    if flags.review and not flags.replay:
        cli.error("review is only for the existing sealed smoke run")
    repository, sealed = exercise(flags.repo, flags.output, flags.replay)
    if flags.review:
        require(json.loads((flags.output/"review.json").read_bytes()) ==
                review(flags.repo, repository, sealed), "different review")
