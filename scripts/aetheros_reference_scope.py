"""Post-evaluation diagnostic. Can an already frozen excerpt express the exact upstream edit?

No model calls, candidate edits or changes to the score. A rejection of this particular
reference representation says nothing about other valid solutions to the same task.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import pair_agent, patch_v2, study_v2 as study
from aetheros.history.admission import require
from aetheros.ledger.models import canonical_json

# Sole changed functions, from the three historical diffs. Never used by the agent.
CHANGED = {"N1": "NodeReplaceManager.apply_replacements", "N2": "NumberConvertNode.execute",
           "N3": "merge_nested_dicts"}


def anchor(old, new, cite):
    """Find a minimal unique whole-line context for one contiguous replacement."""
    a, b = (text.decode().split("\n") for text in (old, new))
    i, j, k = 0, len(a), len(b)
    while i < min(j, k) and a[i] == b[i]:
        i += 1
    while min(j, k) > i and a[j-1] == b[k-1]:
        j -= 1
        k -= 1
    start, end = cite["start"]-1, cite["end"]
    if not start <= i <= j <= end:
        return None
    excerpt = "\n".join(a[start:end])
    for extra in range(17):
        for left in range(extra+1):
            right = extra-left
            if i-left < start or j+right > end:
                continue
            before = "\n".join(a[i-left:j+right])
            if before.strip() and excerpt.find(before) == excerpt.rfind(before):
                return dict(action="edit", before=before, replacement="\n".join(b[i-left:k+right]))
    return None


def evaluate(case, repo, row):
    task = case.inputs(repo)
    fixed, _ = case.judge_files(repo)
    proposal = row["proposal"]
    chosen = proposal["selected"]
    info = dict(slot=row["slot"]["id"], changed=CHANGED[case.key], rank=None,
                chosen=(chosen or {}).get("symbol"), exact_reference="not_retrieved")
    for rank, cite in enumerate(proposal["matches"], 1):
        if cite["path"] != task.target or cite["symbol"] != CHANGED[case.key]:
            continue
        info["rank"] = rank
        pair_agent.excerpt(task, cite)
        source = task.files[task.target]
        edit = anchor(source, fixed, cite)
        if edit is None:
            outcome = "outside_excerpt_or_ambiguous"
        else:
            try:
                module, _ = patch_v2.render(source, cite, canonical_json(edit))
                outcome = "accepted" if module == fixed else "different_bytes"
            except ValueError as exc:
                outcome = str(exc)
        info["exact_reference"] = outcome
        break
    return info


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--index-sha256", required=True)
    args = parser.parse_args()
    root = study.PUBLIC
    sums = (root / "SHA256SUMS").read_bytes()
    require(study.digest(sums) == args.index_sha256, "unknown results")
    plan_hash, batch_hash, result_hash = [line.split()[0] for line in sums.decode().splitlines()]
    plan = study.approved_plan(args.repo, root / "plan.json", plan_hash)
    batch = study.pair_protocol.load_checked(root / "frozen.json", batch_hash)
    report = study.pair_protocol.load_checked(root / "report.json", result_hash)
    jobs = study.reconstruct(args.repo, batch, plan_hash)
    require(study.score(plan, batch, batch_hash, report["grades"]) == report, "wrong score")
    return dict(posthoc=True, affects_score=False, index_sha256=args.index_sha256,
                slots=[evaluate(c, args.repo, row) for c, row, _ in jobs])


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
