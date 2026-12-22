"""Post-score only. Rebuild rankings, compare isolated target functions and replay old edits."""

import argparse
import ast
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import holdout, patch_v3, search_v3, study_v3 as study
from aetheros.history.admission import require
from aetheros.history.pair_protocol import load_checked
from aetheros.history.snapshot import digest
from scripts import aetheros_guard_demo as guard, aetheros_swap_review as swap

DEV = "cbca2b695c3af66b0dd0b398f075c857b446e948d8146171925fcbbe7bda7473"
# Only this post-scoring diagnostic needs reference symbols. Never visible in model inputs.
EXPECTED = {"P1": "SplitImageToTileList.get_grid_coords", "P2": "LTXVCropGuides.crop",
            "P3": "IndexListContextHandler.set_step"}


def target_body(module, symbol):
    cls, method = symbol.split(".")
    node, = [f for c in ast.parse(module).body if isinstance(c, ast.ClassDef) and c.name == cls
             for f in c.body if isinstance(f, ast.FunctionDef) and f.name == method]
    return ast.dump(node)


def retrieval(task, record, target, reencode):
    routes = search_v3.routes(task, record)
    if reencode:
        fresh = search_v3.precompute(task)
        require(all(fresh[k] == record[k] for k in ("binding_sha256", "input_sha256", "vectors_sha256",
                                                    "cosines", "calls", "version")), "encoding drift")

    def route(items):
        return [dict(path=x["path"], symbol=x["symbol"]) for x in items]
    ranked = {name: route(items) for name, items in routes.items()}
    ranks = {name: hits.index(target)+1 if target in hits else None for name, hits in ranked.items()}
    return dict(target=target, ranked=ranked, rank=ranks)


def stats(cases):
    out = {}
    for name in ("bm25", "dense", "hybrid", "fused"):
        ranks = [row["rank"][name] for row in cases.values()]
        out[name] = dict(hit1=ranks.count(1), hit3=sum(r is not None for r in ranks))
    return out


def legacy(source, citation, answer, expected):
    candidate, patch = patch_v3.replay_legacy(source, citation, answer)
    require(digest(candidate) == expected["candidate_sha256"]
            and digest(patch) == expected["patch_sha256"], "different translated edit")
    return dict(candidate_sha256=digest(candidate), patch_sha256=digest(patch))


def development(repo, repos, reencode):
    prior = study.prior.PUBLIC
    data = load_checked(study.PUBLIC / "development.json", DEV)
    require(data["profile"] == search_v3.profile(), "encoder changed")
    for c in holdout.cohort():
        info = data["cases"][c.key]
        actual = retrieval(c.inputs(repo), info["record"], info["target"], reencode)
        require(dict(actual, record=info["record"]) == info, "development ranks changed")
    require(stats(data["cases"]) == data["stats"], "wrong development totals")

    source, cite, goal = guard.prepare(repos)
    proposal = load_checked(prior / "guard/proposal.json",
                            "fa3f2100d5a6864bbb8a9086f30ee93aeb3985b332f616faf57ded44a3ef5e36")
    replayed, _ = guard.recover(source, cite, goal, proposal["turn"])
    require(proposal == replayed, "old guard changed")
    early = legacy(source, cite, proposal["turn"]["response"], proposal)

    case, original, _, _ = swap.original(repo)
    row = load_checked(prior / "frozen.json", swap.BATCH)["rows"][-1]
    task = case.inputs(repo)
    edit, = [e for e in row["events"] if e["stage"] == "edit"]
    reverse = legacy(task.files[task.target], row["proposal"]["selected"],
                     edit["turn"]["response"], original)
    return dict(development_only=True, retrieval=data["stats"], guard=early, recursive=reverse)

def checked(repo, index):
    root = study.PUBLIC
    manifest = (root / "SHA256SUMS").read_bytes()
    require(digest(manifest) == index, "unknown results")
    plan_hash, batch_hash, result_hash = [line.split()[0] for line in manifest.decode().splitlines()]
    plan = study.approved_plan(repo, root / "plan.json", plan_hash)
    batch = load_checked(root / "frozen.json", batch_hash)
    report = load_checked(root / "report.json", result_hash)
    jobs = study.reconstruct(repo, batch, plan_hash)
    require(study.score(plan, batch, batch_hash, report["grades"]) == report, "wrong score")
    return jobs, report


def pairs(repo, index, reencode):
    jobs, report = checked(repo, index)
    cases, slots = {}, {}
    modern = {c.key: row["proposal"]["candidate_sha256"]
              for c, row, _ in jobs if row["arm"] == "B"}
    for (case, row, patch), grade in zip(jobs, report["grades"], strict=True):
        task = case.inputs(repo)
        target = dict(path=task.target, symbol=EXPECTED[case.key])
        proposal = row["proposal"]
        choice = proposal["selected"] or {}
        same = all(choice.get(k) == v for k, v in target.items())
        if row["arm"] == "B":
            cases[case.key] = retrieval(task, row["index"], target, reencode)
        equivalent = None
        if patch and grade["tree"]:
            tree, module = case.apply(repo, patch, proposal["candidate_sha256"])
            require(tree == grade["tree"], "changed application")
            upstream, _ = case.judge_files(repo)
            equivalent = target_body(module, target["symbol"]) == target_body(upstream, target["symbol"])
        detail = dict(target_selected=same, same_target_ast=equivalent)
        # Distinguish a change in what the model wrote from an acceptance-policy change.
        if row["arm"] == "A" and same and not patch:
            for event in row["events"]:
                if event["stage"] == "edit" and "turn" in event:
                    try:
                        translated, _ = patch_v3.replay_legacy(
                            task.files[task.target], choice, event["turn"]["response"])
                    except ValueError:
                        detail["translated"] = "not_renderable"
                    else:
                        detail["translated"] = digest(translated)
                        detail["identical_to_b"] = digest(translated) == modern[case.key]
        slots[row["slot"]["id"]] = detail
    for case, row, _ in jobs:
        route = "hybrid" if row["arm"] == "A" else "fused"
        chosen = [dict(path=x["path"], symbol=x["symbol"]) for x in row["proposal"]["matches"]]
        require(cases[case.key]["ranked"][route] == chosen, "rank replay mismatch")
    return dict(posthoc=True, affects_score=False, index_sha256=index, cases=cases,
                retrieval=stats(cases), slots=slots)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--repo", type=Path, required=True)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--development-repos", type=Path)
    group.add_argument("--index-sha256")
    cli.add_argument("--reencode", action="store_true", help="Run local BGE-M3 again and verify every vector digest")
    args = cli.parse_args()
    if args.development_repos:
        return development(args.repo, args.development_repos, args.reencode)
    return pairs(args.repo, args.index_sha256, args.reencode)


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
