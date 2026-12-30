"""Audit held task identities against R5-07 tracked text without fetching history."""

import argparse
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_contrast_study import EV, read, write, require, same
from aetheros.workbench.local_repository import git, ENV

BASE = "7041a7c2997f756dbecb92b8a77fa90a256ad9ef"


def old_ids(base=BASE):
    paths = git(EV.parents[2], "ls-tree", "-r", "--name-only", base).decode().splitlines()
    ids = set()
    for name in paths:
        if Path(name).suffix not in {
            ".md",
            ".json",
            ".txt",
            ".py",
            ".jsonl",
            ".html",
            ".csv",
            ".yaml",
            ".yml",
        }:
            continue
        data = git(EV.parents[2], "cat-file", "blob", base + ":" + name)
        ids.update(h.decode() for h in re.findall(rb"(?<![0-9a-f])[a-f0-9]{40}(?![0-9a-f])", data))
    return ids


def patchid(root, commit):
    data = git(root, "show", "--no-ext-diff", "--no-textconv", "--format=", commit, "--", "*.py")
    parts = subprocess.check_output(["git", "patch-id", "--stable"], input=data, env=ENV).split()
    return parts[0].decode() if parts else None


def audit(roots):
    old = old_ids()
    seen = set()
    previous = {}
    records = {}
    controls = read(EV / "answers.json")
    for key, item in read(EV / "tickets.json").items():
        name = item["repo"]
        root = roots / (name + ".git")
        if name not in previous:
            commits = set(git(root, "rev-list", "--all", "--no-merges").decode().splitlines())
            previous[name] = {patchid(root, c) for c in sorted(commits & old)}
        fixed = controls[key]["fixed"]
        require(fixed not in old and item["parent"] not in old, "prior task overlap")
        same(git(root, "rev-parse", fixed + "^").decode().strip(), item["parent"])
        value = patchid(root, fixed)
        require(
            value and value not in seen and value not in previous[name], "duplicate Python patch"
        )
        seen.add(value)
        records[key] = value
    return dict(
        base=BASE,
        prior_hashes=len(old),
        prior_patch_counts={k: len(v - {None}) for k, v in previous.items()},
        patches=records,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", type=Path)
    args = parser.parse_args()
    result = audit(args.roots)
    dest = EV / "history.json"
    if dest.exists():
        same(read(dest), result)
    else:
        write(dest, result)
    print(result["prior_patch_counts"])
